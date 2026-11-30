locals {
  # Two CIDR ranges overlap when they are equal after both are cut to the shorter prefix.
  new_cidrs = {
    subnet_cidr   = var.subnet_cidr
    pods_cidr     = var.pods_cidr
    services_cidr = var.services_cidr
  }
  cidr_pairs = concat(
    flatten([for name, cidr in local.new_cidrs : [for r in var.reserved_cidrs : { a = cidr, b = r, label = "${name} ${cidr} overlaps ${r}, which is already in use" }]]),
    [
      { a = var.subnet_cidr, b = var.pods_cidr, label = "subnet_cidr ${var.subnet_cidr} overlaps pods_cidr ${var.pods_cidr}" },
      { a = var.subnet_cidr, b = var.services_cidr, label = "subnet_cidr ${var.subnet_cidr} overlaps services_cidr ${var.services_cidr}" },
      { a = var.pods_cidr, b = var.services_cidr, label = "pods_cidr ${var.pods_cidr} overlaps services_cidr ${var.services_cidr}" },
    ]
  )
  cidr_overlaps = [
    for p in local.cidr_pairs : p.label
    if cidrhost("${cidrhost(p.a, 0)}/${min(tonumber(split("/", p.a)[1]), tonumber(split("/", p.b)[1]))}", 0) ==
    cidrhost("${cidrhost(p.b, 0)}/${min(tonumber(split("/", p.a)[1]), tonumber(split("/", p.b)[1]))}", 0)
  ]
  zones_outside = [for z in concat([var.zone], var.zones) : z if !startswith(z, "${var.region}-")]
}

# Checks that compare more than one variable. Everything depends on this, so a bad value stops the plan.
resource "terraform_data" "preflight" {
  lifecycle {
    precondition {
      condition     = var.create_vpc || var.vpc_id != null
      error_message = "Set vpc_id to an existing VPC, or create_vpc = true to make one."
    }
    precondition {
      condition     = !(var.create_vpc && var.vpc_id != null)
      error_message = "Set vpc_id or create_vpc, not both."
    }
    precondition {
      condition     = length(local.zones_outside) == 0
      error_message = "These zones are not in region ${var.region}: ${join(", ", local.zones_outside)}."
    }
    precondition {
      condition     = length(local.cidr_overlaps) == 0
      error_message = "Address ranges overlap: ${join("; ", local.cidr_overlaps)}."
    }
  }
}
