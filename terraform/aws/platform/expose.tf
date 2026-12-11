# Optional: the UI and Grafana on load balancers that only the allowed ranges can reach.
# With no ranges, both stay inside the cluster. An AWS load balancer has a DNS name, not a
# reserved address, so the URLs are read from the Services once they exist.

data "http" "my_ip" {
  count = var.ui_allow_my_ip ? 1 : 0
  url   = "https://ipv4.icanhazip.com"
}

locals {
  ui_cidrs = distinct(concat(var.ui_allowed_cidrs, [for r in data.http.my_ip : "${chomp(r.response_body)}/32"]))
  exposed  = length(local.ui_cidrs) > 0

  grafana_ingress = try(data.kubernetes_service_v1.grafana[0].status[0].load_balancer[0].ingress[0], null)
  ui_ingress      = try(data.kubernetes_service_v1.ui[0].status[0].load_balancer[0].ingress[0], null)
  grafana_host    = try(coalesce(local.grafana_ingress.hostname, local.grafana_ingress.ip), "")
  ui_host         = try(coalesce(local.ui_ingress.hostname, local.ui_ingress.ip), "")
  grafana_url     = local.exposed && local.grafana_host != "" ? "http://${local.grafana_host}" : "http://localhost:3000"
}

data "kubernetes_service_v1" "grafana" {
  count = local.exposed ? 1 : 0
  metadata {
    name      = "kube-prometheus-stack-grafana"
    namespace = helm_release.kube_prometheus_stack.namespace
  }
  depends_on = [helm_release.kube_prometheus_stack]
}

data "kubernetes_service_v1" "ui" {
  count = local.exposed ? 1 : 0
  metadata {
    name      = "cluster-manager"
    namespace = helm_release.cluster_manager.namespace
  }
  depends_on = [helm_release.cluster_manager]
}

output "ui_url" {
  description = "Where the UI is. Only the allowed ranges can open it."
  value       = !local.exposed ? "not exposed: use kubectl port-forward (see README)" : local.ui_host != "" ? "http://${local.ui_host}" : "the load balancer has no name yet: run the apply again in a minute"
}

output "grafana_url" {
  value = !local.exposed ? "not exposed: use kubectl port-forward (see README)" : local.grafana_host != "" ? local.grafana_url : "the load balancer has no name yet: run the apply again in a minute"
}

output "ui_allowed_cidrs" {
  description = "The ranges that can reach the UI and Grafana."
  value       = local.ui_cidrs
}
