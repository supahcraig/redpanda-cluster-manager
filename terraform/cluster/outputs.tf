output "node_pool" {
  description = "The one node pool, over every zone."
  value       = google_container_node_pool.brokers.name
}

output "reservations" {
  description = "The reservation in each zone, by zone. They share one name."
  value       = { for zone, r in google_compute_reservation.brokers : zone => r.name }
}

output "zones" {
  value = var.zones
}

output "brokers_per_zone" {
  value = local.brokers_per_zone
}
