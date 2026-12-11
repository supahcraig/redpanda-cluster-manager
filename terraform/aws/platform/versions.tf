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

# A short-lived token for the host cluster, as `aws eks get-token` gives. It is not written to the state.
data "aws_eks_cluster_auth" "host" {
  name = local.install.cluster_name
}

provider "kubernetes" {
  host                   = local.install.cluster_endpoint
  cluster_ca_certificate = base64decode(local.install.cluster_ca)
  token                  = data.aws_eks_cluster_auth.host.token
}

provider "helm" {
  kubernetes = {
    host                   = local.install.cluster_endpoint
    cluster_ca_certificate = base64decode(local.install.cluster_ca)
    token                  = data.aws_eks_cluster_auth.host.token
  }
}
