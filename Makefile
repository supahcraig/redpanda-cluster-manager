PY := .venv/bin/python

.PHONY: test backend-test render-check
backend-test:
	$(PY) -m pytest -q

render-check:
	scripts/render-check.sh

terraform-test:
	terraform/cluster/tests/validation.sh

frontend-test:
	cd frontend && npx vitest run

install-test:
	scripts/tests/test_install.sh

test: backend-test render-check terraform-test frontend-test install-test
	@echo "all offline checks passed"

# IMAGE=<registry>/<name>:<tag>. GKE nodes are amd64.
image:
	@test -n "$(IMAGE)" || { echo "usage: make image IMAGE=<registry>/cluster-manager:<tag>" >&2; exit 1; }
	docker build --platform linux/amd64 -t $(IMAGE) .

# The whole UI against stand-ins for Terraform and Kubernetes. Touches no cloud and no cluster.
local:
	scripts/run-local.sh $(PORT)
