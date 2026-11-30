output "project_id" {
  value = var.project_id
}

output "region" {
  value = var.region
}

output "zones" {
  value = var.zones
}

output "default_client_cidrs" {
  value = var.default_client_cidrs
}

output "vpc_id" {
  value = local.vpc_id
}

output "cluster_name" {
  value = google_container_cluster.host.name
}

output "cluster_location" {
  value = google_container_cluster.host.location
}

output "cluster_dns_endpoint" {
  value = google_container_cluster.host.control_plane_endpoints_config[0].dns_endpoint_config[0].endpoint
}

output "state_bucket" {
  value = google_storage_bucket.state.name
}

output "control_plane_service_account" {
  value = google_service_account.control_plane.email
}

output "node_service_account" {
  value = google_service_account.nodes.email
}

output "kube_context" {
  value = "gke_${var.project_id}_${var.zone}_${var.name}"
}

output "kubeconfig_command" {
  value = "gcloud container clusters get-credentials ${var.name} --zone ${var.zone} --project ${var.project_id} --dns-endpoint"
}
