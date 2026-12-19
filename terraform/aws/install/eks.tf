# The host cluster: every Redpanda cluster is a group of nodes and a namespace in it.

resource "aws_iam_role" "cluster" {
  name = "${var.name}-cluster"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "eks.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "cluster" {
  role       = aws_iam_role.cluster.name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/AmazonEKSClusterPolicy"
}

resource "aws_eks_cluster" "host" {
  name     = var.name
  version  = var.kubernetes_version
  role_arn = aws_iam_role.cluster.arn

  # Self-managed nodes join through an access entry, which needs the API mode.
  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = true
  }

  # Only the host zones: adding a zone to var.zones never changes the control plane's subnets.
  vpc_config {
    subnet_ids              = [for z in local.host_zones : aws_subnet.private[z].id]
    endpoint_public_access  = true
    endpoint_private_access = true
  }

  # Kept on standard support: the version is changed here, deliberately, never by AWS extending it.
  upgrade_policy {
    support_type = "STANDARD"
  }

  depends_on = [aws_iam_role_policy_attachment.cluster, aws_route_table_association.private]
}

# --- system nodes: the control plane pod, the operator, monitoring ---

resource "aws_iam_role" "system_nodes" {
  name = "${var.name}-system-nodes"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

locals {
  node_policies = ["AmazonEKSWorkerNodePolicy", "AmazonEC2ContainerRegistryPullOnly", "AmazonEKS_CNI_Policy"]
}

resource "aws_iam_role_policy_attachment" "system_nodes" {
  for_each   = toset(local.node_policies)
  role       = aws_iam_role.system_nodes.name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/${each.value}"
}

resource "aws_eks_node_group" "system" {
  cluster_name    = aws_eks_cluster.host.name
  node_group_name = "system"
  node_role_arn   = aws_iam_role.system_nodes.arn
  subnet_ids      = [for z in local.host_zones : aws_subnet.private[z].id]
  instance_types  = [var.system_instance_type]
  ami_type        = "AL2023_x86_64_STANDARD"
  release_version = var.node_release_version

  scaling_config {
    desired_size = var.system_node_count
    min_size     = var.system_node_count
    max_size     = var.system_node_count
  }

  depends_on = [aws_iam_role_policy_attachment.system_nodes, aws_nat_gateway.this, terraform_data.eni_cleanup]
}

# On destroy only. The network plugin can leave a pod-networking interface behind when a node is terminated,
# and a subnet holding one cannot be deleted. Destroy runs in reverse: the nodes go first (they depend on
# this), then this removes what they left, then the subnets (which this depends on) are removed.
# It also runs before the cluster is removed (it takes the name from the cluster): EKS deletes the cluster's
# own security group with the cluster, and cannot while a leftover interface still uses it.
# Run with -chdir=terraform/aws/install or from that directory, as the Makefile does.
resource "terraform_data" "eni_cleanup" {
  input = {
    region  = var.region
    cluster = aws_eks_cluster.host.name
    subnets = [for s in aws_subnet.private : s.id]
  }

  provisioner "local-exec" {
    when       = destroy
    command    = "../../../scripts/aws-clean-enis.sh ${self.input.region} ${self.input.cluster}"
    on_failure = continue
  }
}

# --- add-ons, at pinned versions ---

resource "aws_eks_addon" "network" {
  for_each                    = toset(["vpc-cni", "kube-proxy", "eks-pod-identity-agent"])
  cluster_name                = aws_eks_cluster.host.name
  addon_name                  = each.value
  addon_version               = var.addon_versions[each.value]
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"
}

resource "aws_eks_addon" "coredns" {
  cluster_name                = aws_eks_cluster.host.name
  addon_name                  = "coredns"
  addon_version               = var.addon_versions["coredns"]
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"

  depends_on = [aws_eks_node_group.system] # its pods need nodes to become ready
}

# EBS volumes, for one thing only: the control plane's own small data volume. Brokers use local NVMe.
resource "aws_iam_role" "ebs_csi" {
  name               = "${var.name}-ebs-csi"
  assume_role_policy = local.pod_identity_trust
}

resource "aws_iam_role_policy_attachment" "ebs_csi" {
  role       = aws_iam_role.ebs_csi.name
  policy_arn = "arn:${data.aws_partition.current.partition}:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy"
}

resource "aws_eks_addon" "ebs_csi" {
  cluster_name                = aws_eks_cluster.host.name
  addon_name                  = "aws-ebs-csi-driver"
  addon_version               = var.addon_versions["aws-ebs-csi-driver"]
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"

  pod_identity_association {
    role_arn        = aws_iam_role.ebs_csi.arn
    service_account = "ebs-csi-controller-sa"
  }

  depends_on = [aws_eks_node_group.system, aws_eks_addon.network, aws_iam_role_policy_attachment.ebs_csi]
}
