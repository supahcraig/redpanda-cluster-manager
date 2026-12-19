locals {
  host_zones  = var.host_zones != null ? var.host_zones : slice(var.zones, 0, 2)
  cidr_prefix = tonumber(split("/", var.cidr)[1])

  # What cidr must not overlap: what the user names, and every subnet an existing VPC already has.
  taken = concat(
    [for r in var.reserved_cidrs : { cidr = r, what = "which is listed in reserved_cidrs" }],
    # Not this install's own subnets: once they exist they are inside cidr by design.
    [for s in data.aws_subnet.existing : { cidr = s.cidr_block, what = "which is subnet ${s.id} of the VPC" }
    if !startswith(lookup(s.tags, "Name", ""), "${var.name}-")],
  )
  # Two CIDR ranges overlap when they are equal after both are cut to the shorter prefix.
  cidr_overlaps = [
    for t in local.taken : "cidr ${var.cidr} overlaps ${t.cidr}, ${t.what}"
    if cidrhost("${cidrhost(var.cidr, 0)}/${min(local.cidr_prefix, tonumber(split("/", t.cidr)[1]))}", 0) ==
    cidrhost("${cidrhost(t.cidr, 0)}/${min(local.cidr_prefix, tonumber(split("/", t.cidr)[1]))}", 0)
  ]
  # In an existing VPC, cidr must lie inside one of the VPC's own ranges.
  vpc_ranges = var.create_vpc ? [] : [for a in data.aws_vpc.existing[0].cidr_block_associations : a.cidr_block]
  inside_vpc = var.create_vpc || anytrue([
    for r in local.vpc_ranges : local.cidr_prefix >= tonumber(split("/", r)[1]) &&
    cidrhost("${cidrhost(var.cidr, 0)}/${split("/", r)[1]}", 0) == cidrhost(r, 0)
  ])
  zones_outside = [for z in var.zones : z if !can(regex("^${var.region}[a-g]$", z))]
  host_outside  = [for z in local.host_zones : z if !contains(var.zones, z)]
}

# Checks that compare more than one value. Everything depends on this, so a bad value stops the plan.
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
      condition     = length(local.host_outside) == 0
      error_message = "host_zones must also be in zones; these are not: ${join(", ", local.host_outside)}."
    }
    precondition {
      condition     = local.inside_vpc
      error_message = "cidr ${var.cidr} is not inside the VPC's ranges (${join(", ", local.vpc_ranges)}). Choose a free block within them."
    }
    precondition {
      condition     = length(local.cidr_overlaps) == 0
      error_message = "Address ranges overlap: ${join("; ", local.cidr_overlaps)}."
    }
  }
}
