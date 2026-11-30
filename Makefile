PY := .venv/bin/python

.PHONY: test backend-test render-check
backend-test:
	$(PY) -m pytest -q

render-check:
	scripts/render-check.sh

terraform-test:
	terraform/cluster/tests/validation.sh

test: backend-test render-check terraform-test
