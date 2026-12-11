locals {
  prefix = "cm-${var.cluster_name}"
  image  = "amazon-eks-node-al2023-${var.architecture}-standard-${var.kubernetes_version}-${var.node_image_release}"
  ports  = [var.kafka_nodeport, 9644]
}

data "aws_eks_cluster" "host" {
  name = var.host_cluster
}

# The pinned node image for this architecture.
data "aws_ssm_parameter" "image" {
  name = "/aws/service/eks/optimized-ami/${var.kubernetes_version}/amazon-linux-2023/${var.architecture}/standard/${local.image}/image_id"
}

# Reserve the brokers' machines before the group asks for them. A zone without capacity fails the
# apply here, with InsufficientInstanceCapacity, and nothing else is created. A reservation bills
# from creation.
resource "aws_ec2_capacity_reservation" "brokers" {
  instance_type     = var.instance_type
  instance_platform = "Linux/UNIX"
  availability_zone = var.zone
  instance_count    = var.broker_count
  tenancy           = "default"

  # Only instances that name this reservation can use it, and it lasts until it is cancelled.
  instance_match_criteria = "targeted"
  end_date_type           = "unlimited"

  tags = { Name = "${local.prefix}-brokers", "cluster-manager-cluster" = var.cluster_name }
}

# Clients reach the brokers on their nodes' private IPs at this cluster's Kafka NodePort, and scrape
# metrics from the broker pods' admin port. Pods use their node's security groups.
resource "aws_security_group" "brokers" {
  name        = local.prefix
  description = "Clients of Redpanda cluster ${var.cluster_name}"
  vpc_id      = var.vpc_id
  tags        = { Name = local.prefix, "cluster-manager-cluster" = var.cluster_name }

  # Nothing is created in a zone that has no capacity.
  depends_on = [aws_ec2_capacity_reservation.brokers]
}

resource "aws_vpc_security_group_ingress_rule" "clients" {
  for_each = { for pair in setproduct(var.client_cidrs, local.ports) : "${pair[0]}:${pair[1]}" => pair }

  security_group_id = aws_security_group.brokers.id
  cidr_ipv4         = each.value[0]
  ip_protocol       = "tcp"
  from_port         = each.value[1]
  to_port           = each.value[1]
}

resource "aws_launch_template" "brokers" {
  name          = local.prefix
  image_id      = nonsensitive(data.aws_ssm_parameter.image.value)
  instance_type = var.instance_type

  iam_instance_profile {
    name = var.node_instance_profile
  }

  # The host's own group lets brokers, system pods and the control plane reach each other.
  vpc_security_group_ids = [aws_security_group.brokers.id, var.host_security_group]

  # Launch into the reservation or not at all: never onto unreserved capacity.
  capacity_reservation_specification {
    capacity_reservation_target {
      capacity_reservation_id = aws_ec2_capacity_reservation.brokers.id
    }
  }

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size           = var.root_volume_gb
      volume_type           = "gp3"
      delete_on_termination = true
    }
  }

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  # Join the host cluster, labelled and tainted for this Redpanda cluster only. No local-disk
  # strategy is set, so the instance-store disks are left raw for csi-driver-lvm to stripe.
  user_data = base64encode(join("\n", [
    "MIME-Version: 1.0",
    "Content-Type: multipart/mixed; boundary=\"BOUNDARY\"",
    "",
    "--BOUNDARY",
    "Content-Type: application/node.eks.aws",
    "",
    yamlencode({
      apiVersion = "node.eks.aws/v1alpha1"
      kind       = "NodeConfig"
      spec = {
        cluster = {
          name                 = data.aws_eks_cluster.host.name
          apiServerEndpoint    = data.aws_eks_cluster.host.endpoint
          certificateAuthority = data.aws_eks_cluster.host.certificate_authority[0].data
          cidr                 = data.aws_eks_cluster.host.kubernetes_network_config[0].service_ipv4_cidr
        }
        kubelet = {
          config = {
            registerWithTaints = [{ key = "cluster-manager/cluster", value = var.cluster_name, effect = "NoSchedule" }]
          }
          flags = ["--node-labels=cluster-manager/cluster=${var.cluster_name}"]
        }
      }
    }),
    "--BOUNDARY--",
    "",
  ]))

  tag_specifications {
    resource_type = "instance"
    tags          = { Name = local.prefix, "cluster-manager-cluster" = var.cluster_name }
  }
}

# One broker per node, in this cluster's own group of the host cluster.
resource "aws_autoscaling_group" "brokers" {
  name                = local.prefix
  vpc_zone_identifier = [var.subnet_id]
  desired_capacity    = var.broker_count
  max_size            = var.broker_count
  # 0, so that one specific machine can be terminated with the group shrinking by one (removing a broker).
  min_size = 0

  launch_template {
    id      = aws_launch_template.brokers.id
    version = aws_launch_template.brokers.latest_version
  }

  # A replaced machine comes back with empty disks, so AWS must not replace or pick one on its own:
  # no replacing an instance it judges unhealthy, no rebalancing, and when the group is asked to
  # shrink it may not choose the instance. The control plane terminates the one it means.
  health_check_type     = "EC2"
  suspended_processes   = ["ReplaceUnhealthy", "AZRebalance"]
  protect_from_scale_in = true

  tag {
    key                 = "kubernetes.io/cluster/${var.host_cluster}"
    value               = "owned"
    propagate_at_launch = true
  }
}
