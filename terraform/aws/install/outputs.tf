output "region" {
  value = var.region
}

output "zones" {
  value = var.zones
}

output "host_zones" {
  value = local.host_zones
}

output "default_client_cidrs" {
  value = var.default_client_cidrs
}

output "vpc_id" {
  value = local.vpc_id
}

output "subnet_ids" {
  description = "The private subnet brokers use in each zone."
  value       = { for z, s in aws_subnet.private : z => s.id }
}

output "cluster_name" {
  value = aws_eks_cluster.host.name
}

output "cluster_endpoint" {
  value = aws_eks_cluster.host.endpoint
}

output "cluster_ca" {
  value = aws_eks_cluster.host.certificate_authority[0].data
}

output "host_security_group" {
  description = "The security group EKS gives the control plane and system nodes. Brokers join it so everything in the cluster can talk."
  value       = aws_eks_cluster.host.vpc_config[0].cluster_security_group_id
}

output "state_bucket" {
  value = aws_s3_bucket.state.bucket
}

output "node_instance_profile" {
  value = aws_iam_instance_profile.brokers.name
}

output "control_plane_namespace" {
  value = var.control_plane_namespace
}

output "kube_context" {
  value = aws_eks_cluster.host.arn
}

output "kubeconfig_command" {
  value = "aws eks update-kubeconfig --region ${var.region} --name ${aws_eks_cluster.host.name}"
}
