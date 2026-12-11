locals {
  # What EKS Pod Identity needs to hand a role to a pod.
  pod_identity_trust = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
    }]
  })
  account   = data.aws_caller_identity.current.account_id
  partition = data.aws_partition.current.partition
}

# --- the state bucket: one object per Redpanda cluster ---

resource "aws_s3_bucket" "state" {
  bucket = "${var.name}-state-${local.account}-${var.region}"
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# --- broker nodes: one role and instance profile for every cluster's machines ---

resource "aws_iam_role" "brokers" {
  name = "${var.name}-brokers"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "brokers" {
  for_each   = toset(local.node_policies)
  role       = aws_iam_role.brokers.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/${each.value}"
}

resource "aws_iam_instance_profile" "brokers" {
  name = "${var.name}-brokers"
  role = aws_iam_role.brokers.name
}

# Lets machines with that role join the host cluster as nodes.
resource "aws_eks_access_entry" "brokers" {
  cluster_name  = aws_eks_cluster.host.name
  principal_arn = aws_iam_role.brokers.arn
  type          = "EC2_LINUX"
}

# --- the control plane pod: runs Terraform for each cluster, reads the EC2 catalogue, deletes one machine ---

resource "aws_iam_role" "control_plane" {
  name               = "${var.name}-control-plane"
  assume_role_policy = local.pod_identity_trust
}

resource "aws_eks_pod_identity_association" "control_plane" {
  cluster_name    = aws_eks_cluster.host.name
  namespace       = var.control_plane_namespace
  service_account = "cluster-manager"
  role_arn        = aws_iam_role.control_plane.arn
}

resource "aws_iam_role_policy" "control_plane" {
  name = "clusters"
  role = aws_iam_role.control_plane.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "State"
        Effect   = "Allow"
        Action   = ["s3:ListBucket", "s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]
      },
      {
        # EC2 does not support resource-level limits on most Describe calls.
        Sid    = "Read"
        Effect = "Allow"
        Action = [
          "ec2:Describe*", "autoscaling:Describe*", "eks:DescribeCluster",
        ]
        Resource = "*"
      },
      {
        Sid      = "NodeImages"
        Effect   = "Allow"
        Action   = ["ssm:GetParameter", "ssm:GetParameters"]
        Resource = "arn:${local.partition}:ssm:${var.region}::parameter/aws/service/eks/optimized-ami/*"
      },
      {
        # What a cluster's Terraform creates, changes and removes, in this region only.
        Sid    = "ClusterMachines"
        Effect = "Allow"
        Action = [
          "ec2:CreateCapacityReservation", "ec2:ModifyCapacityReservation", "ec2:CancelCapacityReservation",
          "ec2:CreateLaunchTemplate", "ec2:CreateLaunchTemplateVersion", "ec2:ModifyLaunchTemplate",
          "ec2:DeleteLaunchTemplate", "ec2:DeleteLaunchTemplateVersions",
          "ec2:CreateSecurityGroup", "ec2:DeleteSecurityGroup",
          "ec2:AuthorizeSecurityGroupIngress", "ec2:RevokeSecurityGroupIngress",
          "ec2:AuthorizeSecurityGroupEgress", "ec2:RevokeSecurityGroupEgress",
          "ec2:CreateTags", "ec2:DeleteTags", "ec2:RunInstances",
        ]
        Resource  = "*"
        Condition = { StringEquals = { "aws:RequestedRegion" = var.region } }
      },
      {
        Sid    = "ClusterGroups"
        Effect = "Allow"
        Action = [
          "autoscaling:CreateAutoScalingGroup", "autoscaling:UpdateAutoScalingGroup", "autoscaling:DeleteAutoScalingGroup",
          "autoscaling:SetDesiredCapacity", "autoscaling:SuspendProcesses", "autoscaling:ResumeProcesses",
          "autoscaling:SetInstanceProtection", "autoscaling:TerminateInstanceInAutoScalingGroup",
          "autoscaling:CreateOrUpdateTags", "autoscaling:DeleteTags",
        ]
        Resource = "arn:${local.partition}:autoscaling:${var.region}:${local.account}:autoScalingGroup:*:autoScalingGroupName/cm-*"
      },
      {
        # A launch template names the brokers' instance profile; creating a group from it passes that role.
        Sid       = "PassBrokerRole"
        Effect    = "Allow"
        Action    = "iam:PassRole"
        Resource  = aws_iam_role.brokers.arn
        Condition = { StringEquals = { "iam:PassedToService" = "ec2.amazonaws.com" } }
      },
      {
        Sid       = "AutoScalingServiceRole"
        Effect    = "Allow"
        Action    = "iam:CreateServiceLinkedRole"
        Resource  = "arn:${local.partition}:iam::${local.account}:role/aws-service-role/autoscaling.amazonaws.com/*"
        Condition = { StringEquals = { "iam:AWSServiceName" = "autoscaling.amazonaws.com" } }
      },
    ]
  })
}
