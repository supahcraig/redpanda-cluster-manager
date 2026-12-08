variable "image" {
  description = "The control plane image, with an exact tag or digest, in a registry the nodes can pull from."
  type        = string

  validation {
    condition     = can(regex("(:[^:/]+|@sha256:[0-9a-f]{64})$", var.image)) && !endswith(var.image, ":latest")
    error_message = "image must carry an exact tag or digest, and must not be latest."
  }
}

variable "redpanda_versions" {
  description = "Redpanda versions the UI offers, newest first."
  type        = list(string)
  default     = ["v26.3.1"]
}

variable "operator_chart_version" {
  type    = string
  default = "26.3.1"
}

variable "csi_driver_lvm_chart_version" {
  description = "Keep at 0.6.0: the GKE guide says newer versions format XFS with an option GKE kernels reject."
  type        = string
  default     = "0.6.0"
}

variable "cert_manager_chart_version" {
  type    = string
  default = "v1.21.3"
}

variable "kube_prometheus_stack_chart_version" {
  type    = string
  default = "93.9.0"
}

variable "lvm_device_pattern" {
  description = "Glob for the local NVMe devices csi-driver-lvm puts in each node's volume group. GCE exposes local SSDs as nvme0n1 to nvme0n<count> (confirmed on redpanda-gke's nodes, 2026-11-24)."
  type        = string
  default     = "/dev/nvme0n*"
}

variable "ui_allowed_cidrs" {
  description = "Ranges allowed to reach the UI and Grafana through load balancers. Empty (with ui_allow_my_ip false) keeps both inside the cluster, reached by kubectl port-forward. The UI has no login: this list is its access control."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for c in var.ui_allowed_cidrs : can(cidrhost(c, 0)) && !endswith(c, "/0")])
    error_message = "ui_allowed_cidrs must be CIDR ranges, and none may be a /0: the UI has no login, so it is never opened to every address."
  }
}

variable "ui_allow_my_ip" {
  description = "Also allow the public address this apply is run from, looked up at https://ipv4.icanhazip.com as the OMB rig does. Apply again after your address changes."
  type        = bool
  default     = false
}
