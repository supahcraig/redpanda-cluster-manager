terraform {
  required_version = ">= 1.7.0"
  required_providers {
    aws        = { source = "hashicorp/aws", version = "= 6.75.0" }
    http       = { source = "hashicorp/http", version = "= 3.6.3" }
    helm       = { source = "hashicorp/helm", version = "= 3.3.0" }
    kubernetes = { source = "hashicorp/kubernetes", version = "= 3.5.0" }
  }
}

# Separate state from terraform/aws/install, so these providers never depend on a
# cluster created in the same apply. The cluster comes from the install's outputs.
data "terraform_remote_state" "install" {
  backend = "local"
  config = {
    path = "${path.module}/../install/terraform.tfstate"
  }
}

locals {
  install = data.terraform_remote_state.install.outputs
}

provider "aws" {
  region = local.install.region
}

# A token for the host cluster lasts 15 minutes. Each provider asks the aws CLI for a fresh one whenever it
# needs one, so an apply that waits at its prompt or runs long does not fail part-way. Nothing is written to the state.
locals {
  cluster_token = {
    api_version = "client.authentication.k8s.io/v1beta1"
    command     = "aws"
    args        = ["eks", "get-token", "--cluster-name", local.install.cluster_name, "--region", local.install.region, "--output", "json"]
  }
}

provider "kubernetes" {
  host                   = local.install.cluster_endpoint
  cluster_ca_certificate = base64decode(local.install.cluster_ca)

  exec {
    api_version = local.cluster_token.api_version
    command     = local.cluster_token.command
    args        = local.cluster_token.args
  }
}

provider "helm" {
  kubernetes = {
    host                   = local.install.cluster_endpoint
    cluster_ca_certificate = base64decode(local.install.cluster_ca)
    exec = {
      api_version = local.cluster_token.api_version
      command     = local.cluster_token.command
      args        = local.cluster_token.args
    }
  }
}
