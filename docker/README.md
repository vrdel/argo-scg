# Rocky 9 Sensu development environment

A single Rocky Linux 9 container runs Sensu backend, Sensu agent, and a local
POEM/WebAPI fixture server. `sensuctl` and the ARGO-SCG commands are available
inside the container. Compose mounts root of the source code checkout read-only
at `/workspace` for execution and read-write at `/home/user/argo-scg-source` for
development. Source edits through either the host or the writable mount are
immediately available to commands running from `/workspace`.

For developing SCG, use an editable installation from `/home/user/argo-scg-source`
in the [`/opt/argo-scg` virtual environment](#python-environments-and-writable-development-paths).
This is the primary development workflow: edit the checkout and run its installed
console commands using the same environment. The container's startup and demo
commands use `/workspace` through source wrappers, which also see those edits.

```text
Host browser / curl
    |
    +-- localhost:3000 --> Sensu web UI
    +-- localhost:8080 --> Sensu HTTP API
    +-- localhost:8081 --> Sensu agent WebSocket API

Rocky 9 container
    |
    +-- sensu-backend <------ sensu-agent (scg-dev-agent, namespace dev)
    |       ^                        |
    |       |                        +-- executes generated checks
    |       |
    +-- scg-reload.py
    |       |
    |       +-- local POEM/WebAPI fixtures (127.0.0.1:8000)
    |
    +-- live source mounts (same host repository checkout)
    |       |
    |       +-- /workspace (read-only)
    |       |       +-- system Python + /usr/local/bin source wrappers
    |       |       +-- runs live source on each command invocation
    |       |           (no editable installation required)
    |       |
    |       +-- /home/user/argo-scg-source (read-write)
    |               +-- edit source; changes also appear in /workspace
    |
    +-- primary SCG development workflow: editable installation
            |
            +-- /opt/argo-scg (Python 3.9 virtual environment, owned by user)
            +-- source /opt/argo-scg/bin/activate
            +-- cd /home/user/argo-scg-source
            +-- make clean && make editable-install
                    |
                    +-- creates importable script symlinks in exec/
                    +-- pip install -e .
                            |
                            +-- virtual environment imports live checkout
                            +-- installs console commands in /opt/argo-scg/bin
```

## Start

From the repository root:

```sh
touch "$HOME/.docker_zsh_history"
cd docker
# Optional: copy .env.example to .env and change credentials or host ports.
docker compose up --build -d --wait
```

Docker Engine and the Compose plugin are required. The first build downloads
Rocky packages and Sensu RPMs from the official `sensu/stable` repository.
Build arguments can select a Sensu version through `SENSU_VERSION`; leaving it
empty installs the current stable backend, agent, and CLI packages.

The image installs `sensu-go-backend`, `sensu-go-agent`, and `sensu-go-cli`
(providing `sensuctl`), plus Python development/build tools, `rpmdevtools`, Git,
Make, and debugging utilities. SCG itself runs from source code checkout rather than
an installed SCG RPM.

Compose automatically loads `docker/.env` for this project. `.env.example` is a
template and is not loaded automatically. To create your local settings:

```sh
cp .env.example .env
```

Useful settings include:

| Variable               | Default            | Purpose                                                                                 |
| ---                    | ---                | ---                                                                                     |
| `SENSU_ADMIN_USER`     | `admin`            | Initial Sensu administrator username                                                    |
| `SENSU_ADMIN_PASSWORD` | `scg-dev-password` | Initial Sensu administrator password                                                    |
| `SENSU_UI_PORT`        | `3000`             | Host port for the web UI                                                                |
| `SENSU_API_PORT`       | `8080`             | Host port for the backend HTTP API                                                      |
| `SENSU_AGENT_PORT`     | `8081`             | Host port for the backend WebSocket listener                                            |
| `SENSU_VERSION`        | empty              | Optional Sensu RPM version to install at build time                                     |
| `USER_SHELL`           | `/bin/bash`        | Login shell assigned to the image's `user` account at build time                        |
| `DOTFILES`             | `false`            | Reserved example setting; currently not connected to a build argument or startup action |

Variables exported in your host shell take precedence over `.env`. When running
from the repository root, you can select the file explicitly:

```sh
docker compose --env-file docker/.env -f docker/compose.yaml up --build -d
```

Changing `USER_SHELL` or `SENSU_VERSION` requires rebuilding the image. The
selected shell must be installed in the image; bash and zsh are included.
`USER_SHELL` sets the account's login shell, not the command used
by `docker compose exec sensu bash` or the container entrypoint.

Open <http://localhost:3000> and select namespace `dev`.

Default login:

- Username: `admin`
- Password: `scg-dev-password`

The Sensu agent uses username `agent` and password `agentpass`. Startup updates
that backend user's password before starting the agent, including when reusing
an existing database. Use `--user agent --password agentpass` when launching
additional agents for this development backend.

Host ports are bound to `127.0.0.1`. The example uses HTTP and development
credentials. Agent communication stays on the container's loopback interface;
embedded etcd ports are not published. No systemd or privileged container is
needed. The processes run as root inside this development container, including
the probes. The Dockerfile also creates a `user` account with UID/GID 1000;
creating that account does not switch the entrypoint or default exec user away
from root. Startup prepares the SCG configuration, logs, and a separate
`sensuctl` profile for `user`, so development commands do not require sudo.

The entrypoint initializes the backend, creates an API key and namespace, starts
the agent, waits for its registration, and loads the demo on the first start.
It supervises all three long-running processes and shuts them down on SIGTERM.
There is no Docker `HEALTHCHECK`. Therefore, `docker compose up --wait` waits for
the container to be running, not for Sensu bootstrap to finish. Before invoking
SCG commands, wait for this message in `docker compose logs -f sensu`:

```text
SCG development environment ready. UI :3000; API :8080; namespace dev.
```

`docker compose ps` reports container state; use the smoke script below to
verify the working backend, agent, and generated checks.

## Verify and inspect

Run these commands from `docker/`:

```sh
docker compose ps
docker compose logs --tail=100 sensu
docker compose exec sensu sensu-backend version
docker compose exec sensu sensu-agent version
docker compose exec sensu sensuctl entity list --namespace dev
docker compose exec sensu sensuctl check list --namespace dev
docker compose exec sensu python3 /workspace/docker/smoke.py
docker compose exec sensu sensuctl event list --namespace dev
```

The smoke check requests actual execution by the agent and verifies successful
events for both a URL override and a topology fallback. It also verifies command
substitution through `Sensu.get_check_run()`, the code used by `scg-run-check`.

```text
scg.dev.http__fallback.local_endpoint-id
    --> --url http://127.0.0.1:8000/probe/health

scg.dev.http__override.local_endpoint-id
    --> --url http://127.0.0.1:8000/probe/override
```

The probe is a small local HTTP check, not the production B2SHARE probe. It
requires `--url`, performs an HTTP request, and reports the exact argument it
received. The generated metric `scg.dev.url` runs once per minute.

Try local command resolution and ad-hoc execution:

```sh
docker compose exec sensu scg-run-check -t dev -c scg.dev.url \
  -e scg.dev.http__fallback.local_endpoint-id

docker compose exec sensu scg-run-check -t dev -c scg.dev.url \
  -e scg.dev.http__override.local_endpoint-id --execute
```

Get a shell or run the unit tests:

```sh
docker compose exec sensu bash
docker compose exec -w /tmp sensu python3 -m unittest discover -s /workspace/tests
```

Python imports are directed through `/opt/scg-install/argo_scg`, a symlink to
`/workspace/modules`. No untracked `argo_scg` symlink is required in the host
checkout. Command wrappers execute the scripts from the live checkout, including
scripts whose host executable bit is not set.

The unit tests run from `/tmp` because some tests create temporary configuration
files in their working directory and `/workspace` is mounted read-only.

## Python environments and writable development paths

The default working directory is `/home/user`. The image includes two separate
Python environments:

| Environment        | Interpreter | Purpose                                             |
| ---                | ---         | ---                                                 |
| `/opt/poetry-tool` | Python 3.12 | Runs Poetry 2 through `/usr/local/bin/poetry`       |
| `/opt/argo-scg`    | Python 3.9  | Available for editable or wheel installation of SCG |

Neither environment is activated automatically. The default `PATH` puts the
system commands and `/usr/local/bin` source wrappers before `/opt/argo-scg/bin`.
The Sensu entrypoint and wrappers therefore use the system `python3` unless you
explicitly change their execution environment.

Compose mounts the named volume `scg-venv` at `/opt/argo-scg`. On first use,
Docker populates it from the virtual environment prepared in the image,
including its `user` ownership. Editable installations and additional packages
installed there survive container recreation and `docker compose down`.
`docker compose down --volumes` deletes this environment along with the other
project volumes. Rebuilding the image does not refresh an existing volume's
Python environment; recreate the volume when you need a fresh one.
When adopting this mount for an existing container, rerun `make editable-install`
after recreation: packages previously installed in the container's writable
layer are not migrated into the new volume.

Compose also provides these host mounts:

| Container path               | Host source                       | Access     |
| ---                          | ---                               | ---        |
| `/workspace`                 | Repository checkout               | Read-only  |
| `/home/user/argo-scg-source` | Same repository checkout          | Read-write |
| `/mnt`                       | Host home directory               | Read-write |
| `/home/user/.zsh_history`    | Host `~/.docker_zsh_history` file | Read-write |

Create the history file before starting Compose, as shown above. Changes through
the writable mounts affect the corresponding host files.

To open a shell as the development account in the writable checkout:

```sh
docker compose exec --user user -w /home/user/argo-scg-source sensu bash
```

### Prepare an editable installation

Use this workflow when developing SCG features and running the installed console
commands against your working checkout.

In the shell opened above, activate the
[`/opt/argo-scg` virtual environment](#python-environments-and-writable-development-paths),
which is owned recursively by `user`, and prepare the writable checkout:

```sh
source /opt/argo-scg/bin/activate
make clean
make editable-install
python -m pip check
```

`make clean` removes build artifacts, Python caches, and temporary script
symlinks. `make editable-install` recreates the importable script symlinks under
`exec/` and runs `pip install -e .` in the active environment, so Python source
changes are available without reinstalling the package. Keep these symlinks
while developing; if you run `make clean` again, rerun `make editable-install`
before using the installed command-line tools.

When working interactively, `source /opt/argo-scg/bin/activate` selects that
environment's Python and installed commands. Console entry points installed by
pip follow `pyproject.toml`; the `/usr/local/bin` source wrappers are created
separately by the Dockerfile.

Editable builds resolve the version from `argo_scg.spec` next to `version.py`,
fall back to its `VERSION` constant if the spec is absent, and honor `BUILD_VER`
when set. The package description is a single line so setuptools can write a
valid metadata summary.

## Develop SCG with live source edits

The editable installation described above is the primary workflow for developing
SCG.

The editable installation maps imports back to the writable checkout. For
example, `scg-reload` resolves to the original script through a symlink created
by `make editable-install`:

```text
Host repository checkout
    |
    +-- bind mount --> /home/user/argo-scg-source/
                           |
                           +-- modules/
                           |     +-- generator.py
                           |     +-- sensu.py
                           |
                           +-- exec/
                                 +-- scg-reload.py (original script)
                                 +-- scg_reload.py -> scg-reload.py (symlink)

/opt/argo-scg/ (activated virtual environment)
    |
    +-- bin/python
    |     |
    |     +-- editable import mapping --> writable checkout
    |           |
    |           +-- argo_scg.generator --> modules/generator.py
    |           +-- argo_scg.sensu     --> modules/sensu.py
    |           +-- argo_scg.exec      --> exec/
    |
    +-- bin/scg-reload (installed console command)
          |
          +-- argo_scg.exec.scg_reload:main
                |
                +-- exec/scg_reload.py -> exec/scg-reload.py
                      (under /home/user/argo-scg-source)
```

The import mapping is managed by setuptools; it does not copy the Python source
into the virtual environment. Save an edit, then run the installed command again
to use the updated source.

The console commands installed in `/opt/argo-scg/bin` map to the original
scripts as follows. Paths under `exec/` are relative to the writable checkout.

| Console command   | Importable script         | Original script           |
| ---               | ---                       | ---                       |
| `scg-reload`      | `exec/scg_reload.py`      | `exec/scg-reload.py`      |
| `scg-ack`         | `exec/scg_ack.py`         | `exec/scg-ack.py`         |
| `scg-run-check`   | `exec/scg_run_check.py`   | `exec/scg-run-check`      |
| `sensu-events`    | `exec/sensu_events.py`    | `exec/sensu-events`       |
| `sensu2publisher` | `exec/sensu2publisher.py` | `exec/sensu2publisher.py` |

The importable scripts in the first four rows are symlinks created by
`make editable-install`. `sensu2publisher.py` already has an importable filename
and needs no symlink. Each console command calls its module's `main()` function.

The container's startup and demo commands use the `/workspace` bind mount,
system Python, and `/usr/local/bin` source wrappers. Those commands can exercise
the same source edits against the running Sensu environment without activating
`/opt/argo-scg`. With Compose, saved host edits are immediately visible at both
mount paths:

```text
Host checkout                     Container
-------------                     ---------
modules/generator.py  ---------->  /workspace/modules/generator.py
modules/sensu.py      ---------->  /workspace/modules/sensu.py
exec/scg-reload.py    ---------->  /workspace/exec/scg-reload.py
tests/               ---------->  /workspace/tests/
docker/fixtures/     ---------->  /workspace/docker/fixtures/
```

The `:ro` mount prevents writes through `/workspace`; use your host editor or
`/home/user/argo-scg-source` to edit the checkout. Both mounts refer to the same
host files. The mount covers the source snapshot copied into the image, so
rebuilding is unnecessary for ordinary SCG source edits.

Each new SCG command starts a Python process that imports your current code.
Existing running Python processes do not automatically reload their imports.
There is no file watcher that runs SCG when you save a file: Sensu keeps its
previously stored checks and entities until you run synchronization again.

```text
Edit and save SCG source on host
              |
              v
Container sees the edited files immediately
              |
              v
Run unit tests using the edited source
              |
              v
Run sync.py: SCG generates and applies configuration to Sensu
              |
              v
Execute checks and inspect real agent events
```

For example, after editing `modules/generator.py`, run these from `docker/`:

```sh
# Run the current tests inside Rocky 9.
docker compose exec -w /tmp sensu \
  python3 -m unittest discover -s /workspace/tests

# Generate and apply configuration using your current SCG source.
docker compose exec sensu python3 /workspace/docker/sync.py

# Inspect the resulting check in the backend.
docker compose exec sensu \
  sensuctl check info scg.dev.url --namespace dev --format json

# Trigger actual agent execution and verify the demo results.
docker compose exec sensu python3 /workspace/docker/smoke.py
```

To verify which source Python imports:

```sh
docker compose exec sensu python3 -c \
  'import os, argo_scg.generator; print(os.path.realpath(argo_scg.generator.__file__))'
```

The result should be `/workspace/modules/generator.py`.

| What you edit                                          | How to exercise the change                                                         |
| ---                                                    | ---                                                                                |
| Existing SCG modules or command scripts                | Run the command again; synchronize if it generates Sensu configuration             |
| Unit tests                                             | Run the tests again                                                                |
| Fixture JSON files                                     | Synchronize; the server reads JSON on every request                                |
| Local probe code                                       | Execute the check again                                                            |
| `fixtures.py` or `start.py`                            | Restart the container to load the edited Python code                               |
| Backend or agent YAML                                  | Restart; agent entity settings already stored in Sensu may also need an API update |
| Dockerfile, installed dependencies, or build arguments | Rebuild the image and recreate the container                                       |
| Compose ports, environment, or mounts                  | Run `docker compose up -d --force-recreate`                                        |

Command wrappers are created at image build time. If you add a new script under
`exec/`, you can immediately run it as
`docker compose exec sensu python3 /workspace/exec/your-script`; rebuild to create
a command wrapper for its name.

The existing smoke script specifically tests the demo URL override and fallback
paths. Add tests or adapt the demo fixtures and verification for your new feature.

## Edit fixtures and synchronize

The fixture service reads JSON files for each request; editing these files on the
host does not require a restart:

| File under `docker/fixtures/` | POEM/WebAPI response                                   |
| ---                           | ---                                                    |
| `metrics.json`                | Metric configurations                                  |
| `profiles.json`               | Metric profiles                                        |
| `endpoints.json`              | Topology endpoints                                     |
| `groups.json`                 | Topology group mapping                                 |
| `overrides.json`              | Global, host attribute, and metric parameter overrides |
| `default-ports.json`          | Default ports                                          |

The fixture service wraps WebAPI responses in `{"data": ...}` and returns POEM
responses directly, as expected by the existing clients. It ignores API tokens
and query filters; it is a local fixture service rather than a full POEM/WebAPI
implementation.

After changing fixtures or generator code:

```sh
docker compose exec sensu python3 /workspace/docker/sync.py
docker compose exec sensu python3 /workspace/docker/smoke.py
```

`sync.py` runs the real `scg-reload.py -t dev` command. It then disables scheduling
for `sensu.cpu.usage` and `sensu.memory.usage` if present. SCG attempts to create
these checks, but they require external Bonsai runtime assets that are not
installed in this example; newer backends reject them while those assets are
absent.
The demo URL check remains scheduled. This keeps the default demo independent
of external probe downloads.

You can also invoke SCG directly:

```sh
docker compose exec sensu scg-reload.py -t dev
```

A direct sync may re-enable the CPU and memory checks. Install their corresponding
Sensu assets if you want to run them, or use `sync.py` to leave them unscheduled.

Startup seeds the demo once. Subsequent restarts preserve your Sensu changes.
Use `sync.py` whenever you want to reapply the fixtures. Changes to the startup
or agent configuration files require a container restart. Dockerfile changes
require a rebuild.

## Restart, rebuild, and recreate

From `docker/`, restart processes after changing their startup code or YAML:

```sh
docker compose restart sensu
```

To rebuild the image and recreate the container, using cached build layers where
possible:

```sh
docker compose up --build -d --force-recreate
```

To rebuild without cached layers and check for a newer Rocky 9 base image:

```sh
docker compose build --no-cache --pull
docker compose up -d --force-recreate
```

`--force-recreate` alone does not rebuild an image, and `restart` does not apply
changed Compose environment variables or mounts. These commands preserve the
named volumes and their Sensu data. Wait for the startup completion message
before running synchronization or smoke checks.

## Configuration and API access

Generated configuration is `/etc/argo-scg/scg.conf`, a symlink to
`/var/lib/scg-dev/scg.conf`. The generated API key is stored at
`/var/lib/scg-dev/api-key`. Startup shares these paths with the development
user's group, without making them world-readable:

| Path                        | Permissions                       | Development-user access             |
| ---                         | ---                               | ---                                 |
| `/var/lib/scg-dev`          | `0750`, group `user`              | Traverse and list                   |
| `/var/lib/scg-dev/scg.conf` | `0660`, group `user`              | Read and update the existing config |
| `/var/lib/scg-dev/api-key`  | `0640`, group `user`              | Read                                |
| `/var/log/argo-scg`         | `2770`, group `user`, default ACL | Write logs and rotate them          |

Existing SCG log files are made group-writable. The directory's setgid bit and
default ACL preserve group write access when either root or `user` creates new
log files, including during rotation. The Dockerfile installs the `acl` tools
used for this setup.

The API key and generated config are not written into the checkout or baked
into the image. These permissions are reapplied on every startup, including
when an older dev-state volume contains root-only files.

Startup also runs `sensuctl configure` separately for root and `user`, using
their own home directories. It then configures both profiles to authenticate
with the validated SCG API key and removes cached access/refresh tokens. This
avoids refresh-token failures during development. Both profiles are refreshed
on each startup; there is no need to copy root's cached tokens or invoke
`sudo sensuctl`. The API key must remain valid in the backend; startup replaces
it if validation fails.

```sh
docker compose exec --user user sensu sensuctl namespace list
docker compose exec --user user sensu sensuctl config view
docker compose exec --user user sensu python3 /workspace/docker/sync.py
docker compose exec --user user sensu python3 /workspace/docker/smoke.py
```

After updating `start.py` in a bind-mounted checkout, restart the container and
wait for the startup completion message to repair existing permissions and
configure both profiles. Rebuild first if your older image lacks `setfacl`:

```sh
docker compose up --build -d --force-recreate
docker compose logs -f sensu
```

Keep the named volumes; no database reset is needed for this permission fix.

Use the key with the host API, for example:

```sh
key=$(docker compose exec -T sensu cat /var/lib/scg-dev/api-key)
curl -H "Authorization: Key $key" \
  http://127.0.0.1:8080/api/core/v2/namespaces/dev/entities
```

To use real POEM/WebAPI data, edit the persisted SCG configuration inside the
container: replace `webapi_url`, `poem_url`, their tokens, and `metricprofiles`.
Keep the local Sensu URL and generated Sensu token. Add any real probes required
by those metric configurations to the image or mount them at their expected
paths, then run `scg-reload.py -t dev`. The sample fixtures and local probe do not
install the production ARGO probe collection.

The existing `scg-reload.py` command without `-t` reconciles all namespaces and
can delete namespaces absent from its configuration. For this single-tenant
sandbox, use `-t dev` as shown above.

## Persistence, credentials, and reset

Compose uses three named volumes:

- `backend-data`: Sensu's embedded database under `/var/lib/sensu`.
- `dev-state`: API key, SCG configuration, bootstrap markers, and agent cache.
- `scg-venv`: `/opt/argo-scg`, including editable installations and development
  dependencies. The editable source itself stays in the host checkout.

Stop without removing data:

```sh
docker compose down
docker compose up -d --wait
```

Admin credentials initialize a new database. Changing `.env` does not change the
password in an existing database. Keep the original credentials for restarts,
or change the Sensu user password and environment consistently.

To delete this sandbox's persisted data and initialize it again:

```sh
docker compose down --volumes
docker compose up -d --wait
```

That reset removes the sandbox's checks, entities, events, credentials,
persisted SCG configuration, and SCG virtual environment. Run
`make editable-install` again in the freshly initialized virtual environment.
Keep `backend-data` and `dev-state` together when moving or restoring Sensu state.

## Build and run without Compose

From the repository root:

```sh
docker build -f docker/Dockerfile -t argo-scg-sensu-dev:rocky9 .
docker run -d --name argo-scg-dev --init \
  -p 127.0.0.1:3000:3000 -p 127.0.0.1:8080:8080 \
  -v argo-scg-backend:/var/lib/sensu \
  -v argo-scg-state:/var/lib/scg-dev \
  -v argo-scg-venv:/opt/argo-scg \
  argo-scg-sensu-dev:rocky9
```

The image contains a snapshot of the source, tests, and fixtures. Compose adds
the live checkout mount for development. To use a live mount with `docker run`,
also pass `-v "$PWD:/workspace:ro"`.

Plain `docker build` does not load `.env`. Pass build settings explicitly, for
example `--build-arg USER_SHELL=/bin/bash` or
`--build-arg SENSU_VERSION=6.15.0`. Without a live source mount, source changes
require rebuilding and recreating the container.

## References

- [Sensu installation and initialization](https://docs.sensu.io/sensu-go/latest/operations/deploy-sensu/install-sensu/)
- [Sensu agent configuration](https://docs.sensu.io/sensu-go/latest/observability-pipeline/observe-schedule/agent/)
- [Sensu API keys](https://docs.sensu.io/sensu-go/latest/api/core/apikeys/)
