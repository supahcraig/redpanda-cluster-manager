terraform {
  required_version = ">= 1.7.0"
  required_providers {
    google     = { source = "hashicorp/google", version = "= 8.12.0" }
    http       = { source = "hashicorp/http", version = "= 3.6.3" }
    helm       = { source = "hashicorp/helm", version = "= 3.3.0" }
    kubernetes = { source = "hashicorp/kubernetes", version = "= 3.5.0" }
  }
}

# Separate state from terraform/install, so these providers never depend on a
# cluster created in the same apply. The cluster comes from the install's outputs.
data "terraform_remote_state" "install" {
  backend = "local"
  config = {
    path = "${path.module}/../install/terraform.tfstate"
  }
}

locals {
  install = data.terraform_remote_state.install.outputs
  # The DNS-based control-plane endpoint: IAM-authorised, publicly trusted certificate.
  cluster_host = "https://${local.install.cluster_dns_endpoint}"
}

provider "google" {
  project = local.install.project_id
}

data "google_client_config" "current" {}

provider "kubernetes" {
  host  = local.cluster_host
  token = data.google_client_config.current.access_token
}

provider "helm" {
  kubernetes = {
    host  = local.cluster_host
    token = data.google_client_config.current.access_token
  }
}
