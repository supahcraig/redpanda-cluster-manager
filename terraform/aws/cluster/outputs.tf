output "node_pools" {
  description = "The Auto Scaling group in each zone, by zone."
  value       = { for zone, g in aws_autoscaling_group.brokers : zone => g.name }
}

output "reservations" {
  description = "The capacity reservation in each zone, by zone."
  value       = { for zone, r in aws_ec2_capacity_reservation.brokers : zone => r.id }
}

output "zones" {
  value = var.zones
}

output "brokers_per_zone" {
  value = local.brokers_per_zone
}
