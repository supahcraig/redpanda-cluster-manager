output "node_pool" {
  value = google_container_node_pool.brokers.name
}

output "reservation" {
  value = google_compute_reservation.brokers.name
}

output "zone" {
  value = var.zone
}
