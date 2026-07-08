.PHONY: lint pylint mypy pyright

lint: pylint mypy pyright

pylint:
	uv run --extra lint pylint soundplay_2/*.py

mypy:
	uv run --extra lint mypy soundplay_2/*.py

pyright:  # For vs.code compat
	PYRIGHT_PYTHON_IGNORE_WARNINGS=1 uv run --extra lint pyright

clean:
	rm -rf *~ .*~ __pycache__ .venv .mypy_cache .pytest_cache

