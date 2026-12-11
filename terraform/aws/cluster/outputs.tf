output "node_pool" {
  value = aws_autoscaling_group.brokers.name
}

output "reservation" {
  value = aws_ec2_capacity_reservation.brokers.id
}

output "zone" {
  value = var.zone
}
