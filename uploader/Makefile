.PHONY: lint pylint mypy pyright

lint: pylint mypy pyright

pylint:
	uv run --extra lint pylint *.py

mypy:
	uv run --extra lint mypy *.py

pyright:  # For vs.code compat
	uv run --extra lint pyright

clean:
	rm -rf *~ .*~ __pycache__ .venv .mypy_cache .pytest_cache

