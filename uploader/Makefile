.PHONY: lint pylint mypy pyright helptest tests clean exe exe-windows

PY_FILES := soundplay_2/*.py sp2_*.py

lint: pylint mypy pyright helptest

pylint:
	uv run --extra lint pylint $(PY_FILES)

mypy:
	uv run --extra lint mypy $(PY_FILES)

pyright:  # For vs.code compat
	PYRIGHT_PYTHON_IGNORE_WARNINGS=1 uv run --extra lint pyright

helptest:
	cd /tmp && $(CURDIR)/sp2_audio.py --help >/dev/null
	cd /tmp && $(CURDIR)/sp2_connection.py --help >/dev/null
	cd /tmp && $(CURDIR)/sp2_uploader.py --help >/dev/null
	cd /tmp && $(CURDIR)/sp2_gui.py --help >/dev/null

tests:
	uv run python -m unittest discover -s test -t . -v

# Stand-alone GUI executable for current OS: dist/sp2_gui
exe:
	uv run --extra build pyinstaller --noconfirm --clean sp2_gui.spec

# Stand-alone GUI executable for Windows: dist/sp2_gui.exe
# Uses Windows Python and PyInstaller under Wine in Docker. Package versions come from uv.lock,
# and are verified by hash. Networking does not work under Wine in Docker, so wheels are downloaded
# by the container's native (Linux) Python, then installed into Windows Python offline.
# If your user cannot access Docker: make exe-windows DOCKER="sudo docker"
WINE_IMAGE ?= mymi14s/ubuntu-wine:24.04-3.11
DOCKER ?= docker
WINE_PYTHON = C:/Python311/python.exe
exe-windows:
	mkdir -p build dist
	uv export --quiet --format requirements-txt --extra build --no-emit-project --no-header --no-hashes \
		--output-file build/requirements-lock.txt
	# Same versions as in uv.lock, but resolved for Windows (no platform markers, which "pip download" can't handle)
	uv pip compile --quiet pyproject.toml --extra build --python-platform windows --python-version 3.11 \
		--generate-hashes --no-header --no-annotate -c build/requirements-lock.txt -o build/requirements-win.txt
	$(DOCKER) run --rm -e WINEDEBUG=-all -e HOST_UID=$$(id -u) -e HOST_GID=$$(id -g) \
		-v "$(CURDIR):/src:ro" -v "$(CURDIR)/dist:/dist" $(WINE_IMAGE) bash -euc '\
		mkdir /work && tar -C /src --exclude=./.venv --exclude=./dist --exclude=./build/sp2_gui -cf - . | tar -C /work -xf - && \
		cd /work && \
		python3.11 -m pip download --quiet --require-hashes --only-binary=:all: --platform win_amd64 \
			--python-version 3.11 --implementation cp -r build/requirements-win.txt -d wheels && \
		wine $(WINE_PYTHON) -m pip install --quiet --no-index --find-links wheels --require-hashes \
			-r build/requirements-win.txt && \
		wine $(WINE_PYTHON) -m PyInstaller --noconfirm --clean --distpath Z:/dist --workpath Z:/tmp/pyi sp2_gui.spec && \
		chown -R $$HOST_UID:$$HOST_GID /dist'
	ls -l dist/sp2_gui.exe

clean:
	rm -rf *~ .*~ __pycache__ */__pycache__ .venv .mypy_cache .pytest_cache build dist

