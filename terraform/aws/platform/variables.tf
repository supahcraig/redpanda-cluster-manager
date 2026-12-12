variable "image_repository" {
  description = "Where the control plane image is pulled from, without a tag. The default is the image GitHub publishes for this repository; set it only to run an image you built yourself, from a registry the nodes can pull from."
  type        = string
  default     = "ghcr.io/supahcraig/redpanda-cluster-manager"

  validation {
    condition     = can(regex("^[^@]*[^:@/]$", var.image_repository)) && !can(regex(":[^/]*$", var.image_repository))
    error_message = "image_repository must not carry a tag or digest: the tag comes from image_tag."
  }
}

variable "image_tag" {
  description = "The control plane image's tag. Left unset, it is the version in the VERSION file at the top of the repository."
  type        = string
  default     = null

  validation {
    condition     = var.image_tag == null || (can(regex("^[A-Za-z0-9_][A-Za-z0-9_.-]*$", var.image_tag)) && var.image_tag != "latest")
    error_message = "image_tag must be an exact tag, and must not be latest."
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
  description = "Keep at 0.6.0, as on GCP, so both clouds run the same storage driver."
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
  description = "Glob (Go filepath.Glob, comma-separated) for the instance-store NVMe disks csi-driver-lvm puts in each node's volume group. It must match each disk exactly once and never the boot disk, which is also NVMe. EC2 gives one disk three names here (the serial, the serial with -ns-1, and the serial with _1); the driver passes every match to one vgcreate, which fails on a repeated disk. Ending the pattern in two hex digits keeps only the bare serial."
  type        = string
  default     = "/dev/disk/by-id/nvme-Amazon_EC2_NVMe_Instance_Storage_AWS*[0-9A-F][0-9A-F]"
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

variable "machine_families" {
  description = "The EC2 families offered the first time the app starts. After that the list is changed in the UI."
  type        = list(string)
  default     = ["m7gd", "i4i"]
}
