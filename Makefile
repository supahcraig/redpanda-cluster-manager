PY := .venv/bin/python

.PHONY: test backend-test render-check install uninstall install-infra image push deploy check-image local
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
	scripts/tests/test_uninstall.sh

test: backend-test render-check terraform-test frontend-test install-test
	@echo "all offline checks passed"

# The image is $(IMAGE_REPOSITORY):$(VERSION). The repository is set once, as image_repository in
# terraform/platform/terraform.tfvars; the version is the VERSION file. GKE nodes are amd64.
PLATFORM_TFVARS  ?= terraform/platform/terraform.tfvars
VERSION          ?= $(shell cat VERSION)
IMAGE_REPOSITORY ?= $(shell sed -n 's/^image_repository *= *"\([^"]*\)".*/\1/p' $(PLATFORM_TFVARS) 2>/dev/null)
IMAGE             = $(IMAGE_REPOSITORY):$(VERSION)
PLATFORM_VARS     = -var image_repository=$(IMAGE_REPOSITORY) -var image_tag=$(VERSION)

check-image:
	@test -n "$(IMAGE_REPOSITORY)" || { echo "no image repository: set image_repository in $(PLATFORM_TFVARS) (see terraform.tfvars.example), or pass IMAGE_REPOSITORY=<registry>/cluster-manager" >&2; exit 1; }
	@test -n "$(VERSION)" -a "$(VERSION)" != latest || { echo "VERSION must be an exact version, not empty and not latest" >&2; exit 1; }

image: check-image
	docker build --platform linux/amd64 -t $(IMAGE) .

push: check-image
	docker push $(IMAGE)

# A release: change VERSION, then `make deploy`. Builds and pushes that version and applies the
# platform step with it. The apply shows its plan and asks before changing anything.
deploy: image push
	terraform -chdir=terraform/platform init -input=false
	terraform -chdir=terraform/platform apply $(PLATFORM_VARS)

# First install: the host cluster (terraform/install), then deploy into it.
install-infra:
	@test -f terraform/install/terraform.tfvars || { echo "no terraform/install/terraform.tfvars: copy terraform.tfvars.example and fill it in" >&2; exit 1; }
	terraform -chdir=terraform/install init -input=false
	terraform -chdir=terraform/install apply

install: check-image install-infra deploy

# The reverse of install. Refuses while any Redpanda cluster still has machines.
uninstall:
	scripts/uninstall.sh

# The whole UI against stand-ins for Terraform and Kubernetes. Touches no cloud and no cluster.
local:
	scripts/run-local.sh $(PORT)
