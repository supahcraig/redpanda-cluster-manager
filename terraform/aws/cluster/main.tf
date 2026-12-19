locals {
  prefix = "cm-${var.cluster_name}"
  image  = "amazon-eks-node-al2023-${var.architecture}-standard-${var.kubernetes_version}-${var.node_image_release}"
  ports  = [var.kafka_nodeport, 9644]

  # The brokers are spread evenly; the preflight check refuses a count that does not divide.
  brokers_per_zone = floor(var.broker_count / length(var.zones))
  zones            = toset(var.zones)
  # Each zone's own resources are named for it as well as for the cluster.
  zone_prefix = { for z in var.zones : z => "${local.prefix}-${z}" }
  # A zone of the region: us-east-2a, or a Local Zone such as us-east-1-bos-1a.
  in_region = "^${var.region}(-[a-z]+-[0-9]+)?[a-z]$"
}

# Checks that involve more than one variable. They fail the plan, before any API call.
resource "terraform_data" "preflight" {
  lifecycle {
    precondition {
      condition     = alltrue([for z in var.zones : can(regex(local.in_region, z))])
      error_message = "zone ${join(", ", [for z in var.zones : z if !can(regex(local.in_region, z))])} is not in region ${var.region}."
    }
    precondition {
      condition     = var.broker_count % length(var.zones) == 0
      error_message = "broker_count ${var.broker_count} cannot be spread evenly over ${length(var.zones)} zones: it must be a multiple of ${length(var.zones)}."
    }
    precondition {
      condition     = alltrue([for z in var.zones : contains(keys(var.subnet_ids), z)])
      error_message = "the install has no private subnet in zone ${join(", ", [for z in var.zones : z if !contains(keys(var.subnet_ids), z)])}."
    }
  }
}

data "aws_eks_cluster" "host" {
  name = var.host_cluster
}

# The pinned node image for this architecture.
data "aws_ssm_parameter" "image" {
  name = "/aws/service/eks/optimized-ami/${var.kubernetes_version}/amazon-linux-2023/${var.architecture}/standard/${local.image}/image_id"
}

# Reserve the brokers' machines before the groups ask for them, one reservation per zone (a
# reservation is for one zone). A zone without capacity fails the apply here, with
# InsufficientInstanceCapacity, and nothing else is created. A reservation bills from creation.
resource "aws_ec2_capacity_reservation" "brokers" {
  for_each = local.zones

  instance_type     = var.instance_type
  instance_platform = "Linux/UNIX"
  availability_zone = each.key
  instance_count    = local.brokers_per_zone
  tenancy           = "default"

  # Only instances that name this reservation can use it, and it lasts until it is cancelled.
  instance_match_criteria = "targeted"
  end_date_type           = "unlimited"

  tags = { Name = "${local.zone_prefix[each.key]}-brokers", "cluster-manager-cluster" = var.cluster_name }

  depends_on = [terraform_data.preflight]
}

# Clients reach the brokers on their nodes' private IPs at this cluster's Kafka NodePort, and scrape
# metrics from the broker pods' admin port. Pods use their node's security groups. One group for the
# cluster: every zone's launch template puts its machines in it.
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

# One launch template per zone, because a launch template names one capacity reservation.
resource "aws_launch_template" "brokers" {
  for_each = local.zones

  name          = local.zone_prefix[each.key]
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
      capacity_reservation_id = aws_ec2_capacity_reservation.brokers[each.key].id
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

# One broker per node, in this cluster's own group of the host cluster: one group per zone, in that
# zone's private subnet, so each launches only into its own zone's reservation.
resource "aws_autoscaling_group" "brokers" {
  for_each = local.zones

  name                = local.zone_prefix[each.key]
  vpc_zone_identifier = [var.subnet_ids[each.key]]
  desired_capacity    = local.brokers_per_zone
  max_size            = local.brokers_per_zone
  # 0, so that one specific machine can be terminated with the group shrinking by one (removing a broker).
  min_size = 0

  launch_template {
    id      = aws_launch_template.brokers[each.key].id
    version = aws_launch_template.brokers[each.key].latest_version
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

  # No zone's machines are asked for until every zone's reservation exists. A zone that refuses then fails the
  # apply with only reservations made, which the control plane releases. (The security group already waits for
  # them; this says it here, where the machines are.)
  depends_on = [aws_ec2_capacity_reservation.brokers]
}
