# Offline tests of the per-cluster module. The AWS provider is mocked, so nothing is called and no
# credentials are needed. Run by tests/validation.sh.

mock_provider "aws" {
  mock_data "aws_eks_cluster" {
    defaults = {
      name                      = "cm-host"
      endpoint                  = "https://example.eks.amazonaws.com"
      certificate_authority     = [{ data = "Y2E=" }]
      kubernetes_network_config = [{ service_ipv4_cidr = "172.20.0.0/16", ip_family = "ipv4", service_ipv6_cidr = "", elastic_load_balancing = [] }]
    }
  }
  mock_data "aws_ssm_parameter" {
    defaults = { value = "ami-0123456789abcdef0" }
  }
  mock_resource "aws_ec2_capacity_reservation" {
    defaults = { id = "cr-0123456789abcdef0" }
  }
  mock_resource "aws_launch_template" {
    defaults = { id = "lt-0123456789abcdef0", latest_version = 1 }
  }
}

variables {
  region                = "us-east-2"
  zones                 = ["us-east-2a"]
  vpc_id                = "vpc-0123456789abcdef0"
  subnet_ids            = { "us-east-2a" = "subnet-0aaa", "us-east-2b" = "subnet-0bbb", "us-east-2c" = "subnet-0ccc" }
  host_cluster          = "cm-host"
  host_security_group   = "sg-0host"
  node_instance_profile = "cm-host-brokers"
  cluster_name          = "t1"
  instance_type         = "m7gd.2xlarge"
  architecture          = "arm64"
  broker_count          = 3
  kafka_nodeport        = 31100
  client_cidrs          = ["10.1.0.0/16"]
}

run "one_zone" {
  command = apply

  assert {
    condition     = one(keys(aws_ec2_capacity_reservation.brokers)) == "us-east-2a"
    error_message = "one zone: expected one reservation, in us-east-2a"
  }
  assert {
    condition     = aws_ec2_capacity_reservation.brokers["us-east-2a"].instance_count == 3
    error_message = "one zone: the reservation must hold every broker"
  }
  assert {
    condition     = aws_ec2_capacity_reservation.brokers["us-east-2a"].tags["Name"] == "cm-t1-us-east-2a-brokers"
    error_message = "one zone: reservation Name tag"
  }
  assert {
    condition     = aws_autoscaling_group.brokers["us-east-2a"].name == "cm-t1-us-east-2a"
    error_message = "one zone: group name"
  }
  assert {
    condition     = one(aws_autoscaling_group.brokers["us-east-2a"].vpc_zone_identifier) == "subnet-0aaa"
    error_message = "one zone: the group must use that zone's subnet and no other"
  }
  assert {
    condition     = aws_autoscaling_group.brokers["us-east-2a"].desired_capacity == 3 && aws_autoscaling_group.brokers["us-east-2a"].max_size == 3 && aws_autoscaling_group.brokers["us-east-2a"].min_size == 0
    error_message = "one zone: the group must be 3 desired, 3 max, 0 min"
  }
  assert {
    condition     = aws_launch_template.brokers["us-east-2a"].name == "cm-t1-us-east-2a"
    error_message = "one zone: launch template name"
  }
  assert {
    condition     = aws_launch_template.brokers["us-east-2a"].capacity_reservation_specification[0].capacity_reservation_target[0].capacity_reservation_id == aws_ec2_capacity_reservation.brokers["us-east-2a"].id
    error_message = "one zone: the launch template must name the zone's reservation"
  }
  assert {
    condition     = strcontains(base64decode(aws_launch_template.brokers["us-east-2a"].user_data), "--node-labels=cluster-manager/cluster=t1")
    error_message = "one zone: the node label is missing from the launch template"
  }
  assert {
    condition     = length(aws_vpc_security_group_ingress_rule.clients) == 2
    error_message = "one zone: one client range by two ports is two rules"
  }
  assert {
    condition     = one(output.zones) == "us-east-2a" && output.brokers_per_zone == 3 && output.node_pools["us-east-2a"] == "cm-t1-us-east-2a" && one(keys(output.reservations)) == "us-east-2a"
    error_message = "one zone: outputs"
  }
}

run "three_zones_even" {
  command = apply

  variables {
    zones        = ["us-east-2a", "us-east-2b", "us-east-2c"]
    broker_count = 6
  }

  assert {
    condition     = length(aws_ec2_capacity_reservation.brokers) == 3 && alltrue([for z, r in aws_ec2_capacity_reservation.brokers : r.instance_count == 2 && r.availability_zone == z])
    error_message = "three zones: a reservation of 6 / 3 = 2 in each zone"
  }
  assert {
    condition     = alltrue([for z, g in aws_autoscaling_group.brokers : one(g.vpc_zone_identifier) == var.subnet_ids[z] && g.desired_capacity == 2 && g.max_size == 2])
    error_message = "three zones: each group in its own zone's subnet, 2 machines"
  }
  assert {
    condition     = alltrue([for z, t in aws_launch_template.brokers : contains(t.vpc_security_group_ids, aws_security_group.brokers.id) && strcontains(base64decode(t.user_data), "registerWithTaints")])
    error_message = "three zones: every zone's machines carry the cluster's security group, label and taint"
  }
  assert {
    condition     = length(aws_launch_template.brokers) == 3 && length(aws_autoscaling_group.brokers) == 3
    error_message = "three zones: one launch template and one group per zone"
  }
}

run "two_zones_refused" {
  command = plan
  variables {
    zones        = ["us-east-2a", "us-east-2b"]
    broker_count = 2
  }
  expect_failures = [var.zones]
}

run "three_zones_uneven_refused" {
  command = plan
  variables {
    zones        = ["us-east-2a", "us-east-2b", "us-east-2c"]
    broker_count = 4
  }
  expect_failures = [terraform_data.preflight]
}

run "zone_outside_region_refused" {
  command = plan
  variables {
    zones      = ["us-west-2a"]
    subnet_ids = { "us-west-2a" = "subnet-0aaa" }
  }
  expect_failures = [terraform_data.preflight]
}

run "zone_without_subnet_refused" {
  command = plan
  variables {
    zones      = ["us-east-2a"]
    subnet_ids = { "us-east-2b" = "subnet-0bbb" }
  }
  expect_failures = [terraform_data.preflight]
}

run "zone_named_twice_refused" {
  command = plan
  variables {
    zones = ["us-east-2a", "us-east-2a", "us-east-2b"]
  }
  expect_failures = [var.zones]
}
