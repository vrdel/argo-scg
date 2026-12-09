"""Supervise a single-container Sensu sandbox without systemd."""
import configparser
import json
import os
import pwd
import signal
import subprocess
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
STATE = Path("/var/lib/scg-dev")
API = "http://127.0.0.1:8080"
LOGDIR = Path("/var/log/argo-scg")
children = []


def share_with_user(path, gid, mode):
    os.chown(path, -1, gid)
    path.chmod(mode)


def register_api_key(username, bearer, gid):
    key_file = STATE / "api-key"
    key = key_file.read_text().strip() if key_file.exists() else ""
    if not key or not requests.get(
        API + "/api/core/v2/namespaces", headers={"Authorization": f"Key {key}"},
        timeout=5,
    ).ok:
        response = requests.post(
            API + "/api/core/v2/apikeys", headers=bearer,
            json={"username": username}, timeout=10,
        )
        response.raise_for_status()
        key = response.headers["Location"].rstrip("/").rsplit("/", 1)[-1]
        key_file.write_text(key + "\n")
    share_with_user(key_file, gid, 0o640)
    return key


def configure_cli_api_key(home, key):
    cluster_path = Path(home) / ".config/sensu/sensuctl/cluster"
    cluster = json.loads(cluster_path.read_text())
    cluster["APIKey"] = key
    for field in ("access_token", "refresh_token", "expires_at"):
        cluster.pop(field, None)
    # Writing in place preserves the profile's owner, including for user.
    cluster_path.write_text(json.dumps(cluster, indent=2) + "\n")
    cluster_path.chmod(0o600)


def configure_sensuctl(username, password, key, developer):
    configure = [
        "sensuctl", "configure", "-n", "--url", API,
        "--username", username, "--password", password, "--namespace", "dev",
    ]
    subprocess.run(configure, check=True, timeout=30)
    subprocess.run(
        configure,
        user=developer.pw_uid,
        group=developer.pw_gid,
        extra_groups=os.getgrouplist(developer.pw_name, developer.pw_gid),
        env={
            **os.environ,
            "HOME": developer.pw_dir,
            "USER": developer.pw_name,
            "LOGNAME": developer.pw_name,
        },
        check=True, timeout=30,
    )
    # Use the same validated API key as SCG instead of cached login tokens.
    configure_cli_api_key(Path.home(), key)
    configure_cli_api_key(developer.pw_dir, key)


def create_dev_namespace(headers):
    response = requests.put(
        API + "/api/core/v2/namespaces/dev", headers=headers,
        json={"name": "dev"}, timeout=10,
    )
    response.raise_for_status()


def generate_scg_config(key, gid):
    config_path = STATE / "scg.conf"
    config = configparser.ConfigParser()
    if config_path.exists():
        config.read(config_path)
    else:
        config.read_dict({
            "GENERAL": {"webapi_url": "http://127.0.0.1:8000"},
            "dev": {
                "poem_url": "http://127.0.0.1:8000", "poem_token": "local-fixture",
                "webapi_token": "local-fixture", "metricprofiles": "SCG_DEV",
                "publish": "false", "namespace": "dev",
            },
        })
    config["GENERAL"]["sensu_url"] = API
    config["GENERAL"]["sensu_token"] = key
    with config_path.open("w") as output:
        config.write(output)
    share_with_user(config_path, gid, 0o660)
    link = Path("/etc/argo-scg/scg.conf")
    if not link.is_symlink():
        link.symlink_to(config_path)


def prepare_user_access():
    developer = pwd.getpwnam("user")
    STATE.mkdir(parents=True, exist_ok=True)
    share_with_user(STATE, developer.pw_gid, 0o750)
    LOGDIR.mkdir(parents=True, exist_ok=True)
    share_with_user(LOGDIR, developer.pw_gid, 0o2770)
    # Default ACLs keep root- and user-created logs writable by both accounts,
    # including after rotation, regardless of a command's inherited umask.
    subprocess.run([
        "setfacl", "-m", "d:u::rwx,d:g::rwx,d:o::---", str(LOGDIR),
    ], check=True, timeout=10)
    for logfile in LOGDIR.glob("argo-scg.log*"):
        if logfile.is_file():
            share_with_user(logfile, developer.pw_gid, 0o660)
    return developer


def start(*command):
    process = subprocess.Popen(command)
    children.append(process)
    return process


def wait_for(description, predicate, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for process in children:
            if process.poll() is not None:
                raise RuntimeError(f"{process.args[0]} exited with {process.returncode}")
        try:
            if predicate():
                return
        except (requests.RequestException, KeyError):
            pass
        time.sleep(1)
    raise RuntimeError(f"Timed out waiting for {description}")


def stop(signum=None, frame=None):
    raise SystemExit(0)


def serve_fixtures():
    start("python3", str(ROOT / "fixtures.py"))
    wait_for("fixture HTTP service", lambda: requests.get(
        "http://127.0.0.1:8000/probe/health", timeout=2,
    ).ok)


def configure_agent_password(headers):
    password_hash = subprocess.run(
        ["sensuctl", "user", "hash-password", "agentpass"],
        check=True, capture_output=True, text=True, timeout=30,
    ).stdout.strip()
    response = requests.put(
        API + "/api/core/v2/users/agent/reset_password", headers=headers,
        json={"username": "agent", "password_hash": password_hash}, timeout=10,
    )
    response.raise_for_status()


def register_agent(headers):
    configure_agent_password(headers)
    start("sensu-agent", "start", "--config-file", str(ROOT / "agent.yml"))
    wait_for("agent registration", lambda: requests.get(
        API + "/api/core/v2/namespaces/dev/entities/scg-dev-agent",
        headers=headers, timeout=2,
    ).ok)


def main():
    developer = prepare_user_access()
    (STATE / "ready").unlink(missing_ok=True)
    os.environ.setdefault("SENSU_BACKEND_CLUSTER_ADMIN_USERNAME", "admin")
    os.environ.setdefault("SENSU_BACKEND_CLUSTER_ADMIN_PASSWORD", "scg-dev-password")
    username = os.environ["SENSU_BACKEND_CLUSTER_ADMIN_USERNAME"]
    password = os.environ["SENSU_BACKEND_CLUSTER_ADMIN_PASSWORD"]
    start("sensu-backend", "start", "--config-file", str(ROOT / "backend.yml"))
    wait_for("backend HTTP listener", lambda: requests.get(API + "/health", timeout=2).ok)
    if not (STATE / "initialized").exists():
        subprocess.run(["sensu-backend", "init"], check=True, timeout=90)

    response = requests.get(API + "/auth", auth=(username, password), timeout=10)
    response.raise_for_status()
    bearer = {"Authorization": "Bearer " + response.json()["access_token"]}
    (STATE / "initialized").touch()
    key = register_api_key(username, bearer, developer.pw_gid)
    headers = {"Authorization": f"Key {key}"}
    create_dev_namespace(headers)
    configure_sensuctl(username, password, key, developer)

    generate_scg_config(key, developer.pw_gid)

    serve_fixtures()
    register_agent(headers)
    if not (STATE / "demo-loaded").exists():
        subprocess.run(["python3", str(ROOT / "sync.py")], check=True, timeout=90)
        (STATE / "demo-loaded").touch()
    (STATE / "ready").touch()
    print("SCG development environment ready. UI :3000; API :8080; namespace dev.")
    while True:
        for process in children:
            if process.poll() is not None:
                raise RuntimeError(f"{process.args[0]} exited with {process.returncode}")
        time.sleep(1)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        main()
    finally:
        for process in reversed(children):
            if process.poll() is None:
                process.terminate()
        deadline = time.monotonic() + 20
        for process in children:
            try:
                process.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
