PY := .venv/bin/python

.PHONY: test backend-test render-check
backend-test:
	$(PY) -m pytest -q

render-check:
	scripts/render-check.sh

test: backend-test render-check
