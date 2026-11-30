variable "project_id" {
  type = string
}

variable "region" {
  type = string
}

variable "zone" {
  description = "The zone that holds this cluster's brokers."
  type        = string
}

variable "vpc_id" {
  description = "Self link of the host cluster's VPC. Only a firewall rule is added to it."
  type        = string
}

variable "host_cluster" {
  description = "Name of the host GKE cluster the node pool joins."
  type        = string
}

variable "host_cluster_location" {
  description = "Location (zone) of the host cluster's control plane."
  type        = string
}

variable "node_service_account" {
  description = "Email of the service account the nodes run as (the install's node account)."
  type        = string
}

variable "cluster_name" {
  description = "The Redpanda cluster's name. Every resource here is named cm-<cluster_name>..."
  type        = string

  validation {
    condition     = can(regex("^[a-z]([a-z0-9-]{0,18}[a-z0-9])?$", var.cluster_name))
    error_message = "cluster_name must be 1 to 20 lower-case letters, digits or hyphens, starting with a letter."
  }
}

variable "machine_type" {
  type = string

  validation {
    condition     = can(regex("^n2d-standard-[0-9]+$", var.machine_type))
    error_message = "machine_type must be n2d-standard-<N>, got ${var.machine_type}."
  }
}

variable "broker_count" {
  type = number

  validation {
    condition     = var.broker_count >= 1 && floor(var.broker_count) == var.broker_count
    error_message = "broker_count must be a whole number of 1 or more."
  }
}

variable "local_ssd_count" {
  description = "375 GB local NVMe disks per broker."
  type        = number
}

variable "kafka_nodeport" {
  type = number

  validation {
    condition     = var.kafka_nodeport >= 31100 && var.kafka_nodeport <= 31999
    error_message = "kafka_nodeport must be between 31100 and 31999, the range the control plane allocates from."
  }
}

variable "client_cidrs" {
  description = "Ranges allowed to reach this cluster's Kafka NodePort and the brokers' admin port. Empty: no rule."
  type        = list(string)
  default     = []
}
