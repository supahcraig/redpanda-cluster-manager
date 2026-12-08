# Optional: the UI and Grafana on load balancers that only the allowed ranges can reach,
# as the OMB rig's control plane is. With no ranges, both stay inside the cluster.

data "http" "my_ip" {
  count = var.ui_allow_my_ip ? 1 : 0
  url   = "https://ipv4.icanhazip.com"
}

locals {
  ui_cidrs    = distinct(concat(var.ui_allowed_cidrs, [for r in data.http.my_ip : "${chomp(r.response_body)}/32"]))
  exposed     = length(local.ui_cidrs) > 0
  grafana_url = local.exposed ? "http://${google_compute_address.grafana[0].address}" : "http://localhost:3000"
}

# Reserved, so the URLs stay the same when a service or the control plane is replaced.
resource "google_compute_address" "ui" {
  count  = local.exposed ? 1 : 0
  name   = "${local.install.cluster_name}-ui"
  region = local.install.region
}

resource "google_compute_address" "grafana" {
  count  = local.exposed ? 1 : 0
  name   = "${local.install.cluster_name}-grafana"
  region = local.install.region
}

output "ui_url" {
  description = "Where the UI is. Only the allowed ranges can open it."
  value       = local.exposed ? "http://${google_compute_address.ui[0].address}" : "not exposed: use kubectl port-forward (see README)"
}

output "grafana_url" {
  value = local.exposed ? local.grafana_url : "not exposed: use kubectl port-forward (see README)"
}

output "ui_allowed_cidrs" {
  description = "The ranges that can reach the UI and Grafana."
  value       = local.ui_cidrs
}
