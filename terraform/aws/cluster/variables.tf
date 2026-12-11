variable "region" {
  type = string
}

variable "zone" {
  description = "The zone the brokers are placed in. One zone per cluster."
  type        = string
}

variable "vpc_id" {
  type = string
}

variable "subnet_id" {
  description = "The install's private subnet in that zone."
  type        = string

  validation {
    condition     = startswith(var.subnet_id, "subnet-")
    error_message = "subnet_id is empty or not a subnet: the install has no subnet in this zone."
  }
}

variable "host_cluster" {
  description = "Name of the EKS cluster the brokers join."
  type        = string
}

variable "host_security_group" {
  description = "The host cluster's own security group. Brokers join it so every node and pod in the cluster can talk."
  type        = string
}

variable "node_instance_profile" {
  description = "The instance profile every cluster's brokers use (terraform/aws/install)."
  type        = string
}

variable "cluster_name" {
  type = string

  validation {
    condition     = can(regex("^[a-z]([a-z0-9-]{0,18}[a-z0-9])?$", var.cluster_name))
    error_message = "cluster_name must be 1 to 20 lower-case letters, digits or hyphens, starting with a letter."
  }
}

variable "instance_type" {
  type = string
}

variable "architecture" {
  description = "The instance type's CPU architecture, which decides the node image."
  type        = string

  validation {
    condition     = contains(["x86_64", "arm64"], var.architecture)
    error_message = "architecture must be x86_64 or arm64."
  }
}

variable "broker_count" {
  type = number

  validation {
    condition     = var.broker_count >= 1 && floor(var.broker_count) == var.broker_count
    error_message = "broker_count must be a whole number, 1 or more."
  }
}

variable "kafka_nodeport" {
  type = number

  validation {
    condition     = var.kafka_nodeport >= 30000 && var.kafka_nodeport <= 32767
    error_message = "kafka_nodeport must be in the NodePort range 30000 to 32767."
  }
}

variable "client_cidrs" {
  description = "Ranges allowed to reach the brokers' Kafka port and metrics. Empty: no rule is made."
  type        = list(string)
  default     = []
}

variable "kubernetes_version" {
  description = "The host cluster's minor version; the node image is built for it."
  type        = string
  default     = "1.35"
}

variable "node_image_release" {
  description = "Release of the EKS-optimized AL2023 image (SSM public parameters, read 2026-12-11). Pinned, never `recommended`."
  type        = string
  default     = "v20261210"
}

variable "root_volume_gb" {
  description = "The boot disk: the OS, images and logs. Redpanda's data is on the instance-store disks, not here."
  type        = number
  default     = 100
}
