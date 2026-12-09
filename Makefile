SPECFILE=argo_scg.spec
PKGVERSION=$(shell grep -s '^Version:' $(SPECFILE) | sed -e 's/Version: *//')
SDISTFILE=argo_scg-${PKGVERSION}.tar.gz
RPM_SDISTFILE=argo-scg-${PKGVERSION}.tar.gz
RPM_SPECFILE=argo-scg.spec
EXEC_LINKS=scg-ack.py:scg_ack.py scg-reload.py:scg_reload.py \
           scg-run-check:scg_run_check.py sensu-events:sensu_events.py

.PHONY: srpm rpm wheel-prod sdist sources editable-install wheel-devel test clean create-links remove-links

create-links:
	@set -e; for mapping in ${EXEC_LINKS}; do \
		ln -sfn "$${mapping%:*}" "exec/$${mapping#*:}"; \
	done

remove-links:
	@set -e; for mapping in ${EXEC_LINKS}; do \
		link="exec/$${mapping#*:}"; \
		if [ -L "$$link" ]; then rm -- "$$link"; fi; \
	done

.DEFAULT_GOAL := srpm

srpm: sdist
	rpmbuild -ts --define='dist .el9' ${SDISTFILE}

rpm: sdist
	rpmbuild -ta ${SDISTFILE}

wheel-prod: clean
	poetry install --no-root --with devel; \
	poetry run python3 -m build -w

sdist: clean
	poetry install --no-root --with devel; \
	BUILD_VER=${PKGVERSION} poetry run python3 -m build -s
	mv -f dist/*.tar.gz .

sources: sdist
	# docker/images/utils/build-rpm.sh accepts either project name
	# and expects matching file names.
	cp -f "${SDISTFILE}" "${RPM_SDISTFILE}"
	sed 's|^Source0:.*|Source0:        ${RPM_SDISTFILE}|' "${SPECFILE}" > "${RPM_SPECFILE}"

editable-install: create-links
	pip install -e .

wheel-devel: clean
	+${MAKE} create-links
	@if [ -z "$$BUILD_VER" ]; then \
        export BUILD_VER=$$(grep "VERSION.=" version.py \
			| awk '{print $$3}' \
			| sed 's/\"//g')".dev"$$(date +%Y%m%d); \
		[ -z "$$BUILD_CANDIDATE" ] && \
		export BUILD_VER=$$BUILD_VER"01" || \
		export BUILD_VER=$$BUILD_VER$$BUILD_CANDIDATE; \
    fi; \
	echo "Version $$BUILD_VER"; \
	poetry install --no-root --with devel; \
    poetry run python3 -m build -w
	mv -f dist/*.whl .
	+${MAKE} remove-links

test:
	poetry run pytest -v

clean: remove-links
	rm -rf ${SDISTFILE}
	rm -f "${RPM_SDISTFILE}" "${RPM_SPECFILE}"
	rm -f MANIFEST
	rm -rf dist
	rm -rf argo_scg.egg-info/
	rm -rf **/*.pyc
	rm -rf **/*.pyo
	rm -rf dist build
	rm -rf __pycache__/
	rm -rf **/*__pycache__*
