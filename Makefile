PY := .venv/bin/python

.PHONY: test backend-test
backend-test:
	$(PY) -m pytest -q

test: backend-test
