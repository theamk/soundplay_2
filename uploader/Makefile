.PHONY: lint pylint mypy pyright helptest tests clean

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

clean:
	rm -rf *~ .*~ __pycache__ */__pycache__ .venv .mypy_cache .pytest_cache

