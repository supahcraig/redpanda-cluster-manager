# Offline tests of the AWS install's network: where each zone's subnets go, and what the host cluster uses.
# The AWS provider is mocked and every run only plans, so nothing is called, no credentials are needed and no
# destroy-time script runs. Run by scripts/tests/test_install.sh, which also checks (by reading eks.tf) that
# the host cluster uses only the host zones: subnet IDs are not known at plan time.

mock_provider "aws" {
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "000000000000" }
  }
}

variables {
  region     = "us-east-1"
  create_vpc = true
  cidr       = "10.3.0.0/16"
  zones      = ["us-east-1a", "us-east-1b", "us-east-1c", "us-east-1d", "us-east-1e", "us-east-1f"]
  host_zones = ["us-east-1a", "us-east-1b"]
}

run "every_zone" {
  command = plan

  assert {
    condition     = length(aws_subnet.private) == 6 && length(aws_subnet.public) == 6
    error_message = "every zone listed gets a private and a public subnet"
  }
  assert {
    condition     = aws_subnet.private["us-east-1a"].cidr_block == "10.3.0.0/19" && aws_subnet.private["us-east-1f"].cidr_block == "10.3.160.0/19"
    error_message = "a zone's private subnet is placed by its letter: a first, f sixth"
  }
  assert {
    condition     = aws_subnet.public["us-east-1a"].cidr_block == "10.3.224.0/24" && aws_subnet.public["us-east-1f"].cidr_block == "10.3.229.0/24"
    error_message = "a zone's public subnet is placed by its letter, in the last eighth"
  }
}

# The zones the user's install had, in the order it had them, give each zone the place its letter gives it.
run "order_does_not_move_subnets" {
  command = plan

  variables {
    zones = ["us-east-1d", "us-east-1b", "us-east-1c", "us-east-1a"]
  }

  assert {
    condition     = aws_subnet.private["us-east-1d"].cidr_block == "10.3.96.0/19" && aws_subnet.private["us-east-1a"].cidr_block == "10.3.0.0/19"
    error_message = "reordering zones must not move a zone's subnets"
  }
  assert {
    condition     = aws_subnet.public["us-east-1b"].cidr_block == "10.3.225.0/24"
    error_message = "reordering zones must not move a zone's public subnet"
  }
}

run "seventh_letter_fits" {
  command = plan

  variables {
    zones = ["us-east-1a", "us-east-1b", "us-east-1g"]
  }

  assert {
    condition     = aws_subnet.private["us-east-1g"].cidr_block == "10.3.192.0/19" && aws_subnet.public["us-east-1g"].cidr_block == "10.3.230.0/24"
    error_message = "g is the seventh place, still clear of the public eighth"
  }
}

run "refuses_a_zone_past_g" {
  command = plan

  variables {
    zones = ["us-east-1a", "us-east-1b", "us-east-1h"]
  }

  expect_failures = [var.zones]
}

run "refuses_a_local_zone" {
  command = plan

  variables {
    zones = ["us-east-1a", "us-east-1b", "us-east-1-bos-1a"]
  }

  expect_failures = [var.zones]
}

run "refuses_a_host_zone_not_in_zones" {
  command = plan

  variables {
    zones      = ["us-east-1a", "us-east-1b", "us-east-1c"]
    host_zones = ["us-east-1a", "us-east-1d"]
  }

  expect_failures = [terraform_data.preflight]
}

run "refuses_one_host_zone" {
  command = plan

  variables {
    host_zones = ["us-east-1a"]
  }

  expect_failures = [var.host_zones]
}

run "host_zones_unset_are_the_first_two" {
  command = plan

  variables {
    zones      = ["us-east-1d", "us-east-1b", "us-east-1c"]
    host_zones = null
  }

  assert {
    condition     = join(",", output.host_zones) == "us-east-1d,us-east-1b"
    error_message = "with host_zones unset, the host uses the first two zones, as before"
  }
}
