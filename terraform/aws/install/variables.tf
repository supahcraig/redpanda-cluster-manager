variable "region" {
  description = "The one region this install manages. Another region is another install."
  type        = string
}

variable "zones" {
  description = "Zones a Redpanda cluster may be placed in, in the order \"any zone\" tries them. EKS needs at least two."
  type        = list(string)

  validation {
    condition     = length(var.zones) >= 2 && length(var.zones) <= 3 && length(distinct(var.zones)) == length(var.zones)
    error_message = "zones must list 2 or 3 different zones: EKS needs subnets in at least two, and a Redpanda cluster is in one zone or in the install's three."
  }
}

variable "name" {
  description = "Name of the host cluster and prefix of what this install creates."
  type        = string
  default     = "cm-host"
}

variable "create_vpc" {
  description = "Create a VPC for this install. Leave false and set vpc_id to use an existing one, for example an OMB rig's."
  type        = bool
  default     = false
}

variable "vpc_id" {
  description = "ID of an existing VPC (vpc-...). Subnets, route tables and one NAT gateway are added to it; nothing in it is changed."
  type        = string
  default     = null
}

variable "cidr" {
  description = "The block of addresses this install builds in: the whole range of a new VPC, or a free block inside an existing one. A private and a small public subnet per zone are carved from it."
  type        = string
  default     = "10.3.0.0/16"

  validation {
    condition     = can(cidrhost(var.cidr, 0)) && tonumber(split("/", var.cidr)[1]) <= 19 && tonumber(split("/", var.cidr)[1]) >= 16
    error_message = "cidr must be a block from /16 to /19, so each zone's public subnet is at least a /27."
  }
}

variable "reserved_cidrs" {
  description = "Ranges already in use in the VPC or peered with it, which cidr must not overlap. An existing VPC's own subnets are checked without being listed."
  type        = list(string)
  default     = []
}

variable "default_client_cidrs" {
  description = "Ranges of the machines that will usually connect to the clusters (for example an OMB rig's VPC range). They pre-fill each new cluster's client ranges."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for c in var.default_client_cidrs : can(cidrhost(c, 0))])
    error_message = "default_client_cidrs must be CIDR ranges."
  }
}

variable "kubernetes_version" {
  description = "EKS minor version. 1.35 is the GKE host's, so the operator, chart and monitoring versions are the same on both clouds."
  type        = string
  default     = "1.35"
}

variable "node_release_version" {
  description = "Release of the EKS-optimized AL2023 image the system nodes run (SSM: .../recommended/release_version, read 2026-12-11)."
  type        = string
  default     = "1.35.11-20261210"
}

variable "addon_versions" {
  description = "EKS add-on versions: the defaults for Kubernetes 1.35 in us-east-2 (aws eks describe-addon-versions, read 2026-12-11)."
  type        = map(string)
  default = {
    "vpc-cni"                = "v1.22.4-eksbuild.14"
    "kube-proxy"             = "v1.35.3-eksbuild.75"
    "coredns"                = "v1.13.2-eksbuild.75"
    "eks-pod-identity-agent" = "v1.4.1-eksbuild.3"
    "aws-ebs-csi-driver"     = "v1.69.0-eksbuild.1"
  }
}

variable "system_node_count" {
  type    = number
  default = 2
}

variable "system_instance_type" {
  description = "x86_64 type for the system pods (control plane, operator, monitoring). m7i.xlarge has 4 vCPUs and 16 GiB, as GCP's n2-standard-4 does."
  type        = string
  default     = "m7i.xlarge"
}

variable "control_plane_namespace" {
  type    = string
  default = "cluster-manager"
}
