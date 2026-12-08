PY := .venv/bin/python

.PHONY: test backend-test render-check install image local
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

# Both install steps in order: the host cluster (terraform/install), then what runs in it (terraform/platform).
# Each apply shows its plan and asks before changing anything.
install:
	@test -n "$(IMAGE)" || { echo "usage: make install IMAGE=<registry>/cluster-manager:<tag>" >&2; exit 1; }
	@test -f terraform/install/terraform.tfvars || { echo "no terraform/install/terraform.tfvars: copy terraform.tfvars.example and fill it in" >&2; exit 1; }
	terraform -chdir=terraform/install init -input=false
	terraform -chdir=terraform/install apply
	terraform -chdir=terraform/platform init -input=false
	terraform -chdir=terraform/platform apply -var image=$(IMAGE)

# The whole UI against stand-ins for Terraform and Kubernetes. Touches no cloud and no cluster.
local:
	scripts/run-local.sh $(PORT)
