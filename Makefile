PY := .venv/bin/python

.PHONY: test backend-test render-check setup published install uninstall install-infra image push deploy check-image local
backend-test:
	$(PY) -m pytest -q

render-check:
	scripts/render-check.sh

terraform-test:
	terraform/cluster/tests/validation.sh
	terraform/aws/cluster/tests/validation.sh

frontend-test:
	cd frontend && npx vitest run

install-test:
	scripts/tests/test_install.sh
	scripts/tests/test_uninstall.sh
	scripts/tests/test_uninstall_aws.sh
	scripts/tests/test_aws_setup.sh
	scripts/tests/test_lvm_pattern_aws.sh
	scripts/tests/test_aws_clean_enis.sh

test: backend-test render-check terraform-test frontend-test install-test
	@echo "all offline checks passed"

# The image is $(IMAGE_REPOSITORY):$(VERSION). The repository is set once, as image_repository in
# terraform/platform/terraform.tfvars; the version is the VERSION file. GKE nodes are amd64.
# CLOUD=aws uses the AWS trees (terraform/aws/...). The default is GCP, whose trees are terraform/install and
# terraform/platform.
CLOUD            ?= gcp
TF_DIR           := $(if $(filter aws,$(CLOUD)),terraform/aws,terraform)
PLATFORM_TFVARS  ?= $(TF_DIR)/platform/terraform.tfvars
VERSION          ?= $(shell cat VERSION)
# Installs pull the image GitHub publishes for this repo (.github/workflows/build-image.yml), so nothing is built
# here. Set image_repository in the platform tfvars only to run an image you build yourself; then deploy builds
# and pushes it first.
PUBLISHED        := ghcr.io/supahcraig/redpanda-cluster-manager
IMAGE_REPOSITORY ?= $(or $(shell sed -n 's/^image_repository *= *"\([^"]*\)".*/\1/p' $(PLATFORM_TFVARS) 2>/dev/null),$(PUBLISHED))
OWN_IMAGE         = $(filter-out $(PUBLISHED),$(IMAGE_REPOSITORY))
IMAGE             = $(IMAGE_REPOSITORY):$(VERSION)
PLATFORM_VARS     = -var image_repository=$(IMAGE_REPOSITORY) -var image_tag=$(VERSION)

check-image:
	@test -n "$(IMAGE_REPOSITORY)" || { echo "no image repository: set image_repository in $(PLATFORM_TFVARS) (see terraform.tfvars.example), or pass IMAGE_REPOSITORY=<registry>/cluster-manager" >&2; exit 1; }
	@test -n "$(VERSION)" -a "$(VERSION)" != latest || { echo "VERSION must be an exact version, not empty and not latest" >&2; exit 1; }

# A build of your own says so in the UI: the version, the commit and "local" (and "dirty" with uncommitted changes).
BUILD_COMMIT  = $(shell git rev-parse HEAD 2>/dev/null)
BUILD_DIRTY   = $(if $(shell git status --porcelain --untracked-files=no 2>/dev/null),.dirty)
BUILD_VERSION = $(VERSION)+$(shell git rev-parse --short=7 HEAD 2>/dev/null).local$(BUILD_DIRTY)

image: check-image
	docker build --platform linux/amd64 -t $(IMAGE) \
	  --build-arg CM_BUILD_VERSION=$(BUILD_VERSION) --build-arg CM_BUILD_COMMIT=$(BUILD_COMMIT) \
	  --build-arg CM_BUILD_TIME=$(shell date -u +%Y-%m-%dT%H:%M:%SZ) .

# An ECR repository needs a fresh docker login each time; the registry and region are read from its name.
# Both are read when the push runs, not when make starts: on a first install the settings file that names
# the repository is only written by the setup step.
ECR_REGISTRY = $(if $(findstring .dkr.ecr.,$(IMAGE_REPOSITORY)),$(firstword $(subst /, ,$(IMAGE_REPOSITORY))))
ECR_REGION   = $(word 4,$(subst ., ,$(ECR_REGISTRY)))

push: check-image
	$(if $(ECR_REGISTRY),aws ecr get-login-password --region $(ECR_REGION) | docker login --username AWS --password-stdin $(ECR_REGISTRY))
	docker push $(IMAGE)

# A release: change VERSION and merge to main; GitHub publishes that version. Then `make deploy` checks it is
# published and applies the platform step with it. The apply shows its plan and asks before changing anything.
published: check-image
	scripts/check-published.sh $(IMAGE_REPOSITORY) $(VERSION)

deploy: $(if $(OWN_IMAGE),image push,published)
	terraform -chdir=$(TF_DIR)/platform init -input=false
	terraform -chdir=$(TF_DIR)/platform apply $(PLATFORM_VARS)

# First install: the host cluster (terraform/install), then deploy into it.
install-infra:
	@test -f $(TF_DIR)/install/terraform.tfvars || { echo "no $(TF_DIR)/install/terraform.tfvars: copy terraform.tfvars.example and fill it in" >&2; exit 1; }
	terraform -chdir=$(TF_DIR)/install init -input=false
	terraform -chdir=$(TF_DIR)/install apply

# On AWS nothing has to be filled in first: the settings are worked out (VPC=vpc-... to install inside an
# existing VPC, REGION=... to choose the region).
setup:
	$(if $(filter aws,$(CLOUD)),VPC=$(VPC) REGION=$(REGION) scripts/aws-setup.sh)

install: setup check-image install-infra deploy

# The reverse of install. Refuses while any Redpanda cluster still has machines.
uninstall:
	$(if $(filter aws,$(CLOUD)),scripts/uninstall-aws.sh,scripts/uninstall.sh)

# The whole UI against stand-ins for Terraform and Kubernetes. Touches no cloud and no cluster.
# CLOUD=aws shows the AWS forms, with EC2's instance types read from a recording.
local:
	CM_CLOUD=$(or $(CLOUD),gcp) scripts/run-local.sh $(PORT)
