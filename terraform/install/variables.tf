variable "project_id" {
  type = string
}

variable "region" {
  description = "The one region this install manages. Another region is another install."
  type        = string
}

variable "zone" {
  description = "Zone of the host cluster's control plane and system nodes."
  type        = string
}

variable "zones" {
  description = "Zones a Redpanda cluster may be placed in, in the order \"any zone\" tries them. List every zone the brokers might need: a zone costs nothing until a cluster uses it."
  type        = list(string)

  validation {
    condition     = length(var.zones) >= 1 && length(distinct(var.zones)) == length(var.zones)
    error_message = "zones must list at least one zone, and only different zones."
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
  description = "Self link of an existing VPC. Only a subnet, a router and a NAT are added to it."
  type        = string
  default     = null
}

variable "subnet_cidr" {
  description = "Node range of the new subnet."
  type        = string
  default     = "10.3.0.0/16"
}

variable "pods_cidr" {
  description = "Pod range. Each node takes a /24 of it, so a /16 holds 256 nodes across every Redpanda cluster."
  type        = string
  default     = "10.76.0.0/16"
}

variable "services_cidr" {
  type    = string
  default = "10.77.0.0/20"
}

variable "reserved_cidrs" {
  description = "Ranges already in use in the VPC or peered with it, which the new ranges must not overlap."
  type        = list(string)
  default     = []
}

variable "default_client_cidrs" {
  description = "Ranges of the machines that will usually connect to the clusters (for example an OMB rig's node and pod ranges). They pre-fill each new cluster's client ranges; being in the same VPC is not enough without a firewall rule."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for c in var.default_client_cidrs : can(cidrhost(c, 0))])
    error_message = "default_client_cidrs must be CIDR ranges."
  }
}

variable "system_node_count" {
  type    = number
  default = 2
}

variable "system_machine_type" {
  type    = string
  default = "n2-standard-4"
}

variable "release_channel" {
  description = "GKE release channel. New clusters must be in one; node upgrades are blocked by a maintenance exclusion instead."
  type        = string
  default     = "STABLE"

  validation {
    condition     = contains(["RAPID", "REGULAR", "STABLE", "EXTENDED"], var.release_channel)
    error_message = "release_channel must be RAPID, REGULAR, STABLE or EXTENDED."
  }
}

variable "upgrade_exclusion_start" {
  description = "Start of the maintenance exclusion that blocks minor and node upgrades (RFC 3339). It runs until the minor version's end of support."
  type        = string
  default     = "2026-11-30T00:00:00Z"
}
