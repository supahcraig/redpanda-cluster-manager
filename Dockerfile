# ─── Stage 1: build the React frontend ───────────────────────────────────────
FROM node:20.18.1-slim AS frontend-builder
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ─── Stage 2: Terraform, verified, and its providers ─────────────────────────
FROM python:3.11.11-slim AS terraform
ARG TERRAFORM_VERSION=1.7.4
ARG TARGETARCH=amd64
RUN apt-get update && apt-get install -y --no-install-recommends curl unzip ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /tf
RUN curl -fsSLO "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_${TARGETARCH}.zip" \
 && curl -fsSLO "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_SHA256SUMS" \
 && grep " terraform_${TERRAFORM_VERSION}_linux_${TARGETARCH}.zip$" "terraform_${TERRAFORM_VERSION}_SHA256SUMS" | sha256sum -c - \
 && unzip -q "terraform_${TERRAFORM_VERSION}_linux_${TARGETARCH}.zip" terraform -d /usr/local/bin
# Copy the pinned providers into the image, so the pod needs no registry access at run time.
# One image serves both clouds, so it carries both cluster modules and both providers.
COPY terraform/cluster/ /app/terraform/cluster/
COPY terraform/aws/cluster/ /app/terraform/aws/cluster/
RUN terraform -chdir=/app/terraform/cluster providers mirror /opt/terraform-providers \
 && terraform -chdir=/app/terraform/aws/cluster providers mirror /opt/terraform-providers

# ─── Stage 3: runtime ────────────────────────────────────────────────────────
FROM python:3.11.11-slim AS runtime
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=terraform /usr/local/bin/terraform /usr/local/bin/terraform
COPY --from=terraform /opt/terraform-providers /opt/terraform-providers
COPY terraform/cluster/ /app/terraform/cluster/
COPY terraform/aws/cluster/ /app/terraform/aws/cluster/
COPY backend/*.py ./
COPY backend/routers/ ./routers/
COPY backend/clouds/ ./clouds/
COPY backend/templates/ ./templates/
COPY --from=frontend-builder /frontend/build ./static
# Terraform installs providers only from the copy in the image.
RUN printf 'provider_installation {\n  filesystem_mirror {\n    path = "/opt/terraform-providers"\n  }\n}\n' > /etc/terraformrc \
 && useradd --uid 1000 --create-home app
ENV TF_CLI_CONFIG_FILE=/etc/terraformrc \
    TF_IN_AUTOMATION=1 \
    CM_MODULE_DIR=/app/terraform/cluster \
    PORT=8000
USER 1000
EXPOSE 8000
# What this image is, for the UI and GET /api/meta. Last, so a new commit rebuilds only this layer.
# Set by the publish workflow and `make image`; a plain `docker build` says "dev".
ARG CM_BUILD_VERSION=dev
ARG CM_BUILD_COMMIT=
ARG CM_BUILD_TIME=
LABEL org.opencontainers.image.version="${CM_BUILD_VERSION}" \
      org.opencontainers.image.revision="${CM_BUILD_COMMIT}" \
      org.opencontainers.image.created="${CM_BUILD_TIME}"
ENV CM_BUILD_VERSION="${CM_BUILD_VERSION}" \
    CM_BUILD_COMMIT="${CM_BUILD_COMMIT}" \
    CM_BUILD_TIME="${CM_BUILD_TIME}"
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
