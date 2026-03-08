.PHONY: lint pylint mypy

lint: pylint mypy

pylint:
	uv run --with 'pylint==4.0.5,pyserial' pylint *.py

mypy:
	uv run --with 'mypy==1.19.1,pyserial,types-pyserial' mypy *.py

clean:
	rm -rf *~ .*~ __pycache__ .venc .mypy_cache

