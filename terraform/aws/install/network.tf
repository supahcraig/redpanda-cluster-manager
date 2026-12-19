# The install works inside one block, var.cidr: a new VPC's whole range, or a free block of an existing VPC.
# From it: a private subnet per zone (nodes and pods; the VPC CNI gives pods addresses from the node's subnet)
# and a small public subnet per zone (load balancers and the NAT gateway only).
# Each zone's subnets sit at a place fixed by the zone's letter (a is the first, g the seventh), never by its
# position in var.zones: zones can be added, removed or reordered without moving another zone's subnets.

data "aws_vpc" "existing" {
  count = var.create_vpc ? 0 : 1
  id    = var.vpc_id
}

data "aws_subnets" "existing" {
  count = var.create_vpc ? 0 : 1
  filter {
    name   = "vpc-id"
    values = [var.vpc_id]
  }
}

data "aws_subnet" "existing" {
  for_each = var.create_vpc ? toset([]) : toset(data.aws_subnets.existing[0].ids)
  id       = each.value
}

# An existing VPC's own internet gateway is used; none is added to it.
data "aws_internet_gateway" "existing" {
  count = var.create_vpc ? 0 : 1
  filter {
    name   = "attachment.vpc-id"
    values = [var.vpc_id]
  }
}

resource "aws_vpc" "own" {
  count                = var.create_vpc ? 1 : 0
  cidr_block           = var.cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = var.name }

  depends_on = [terraform_data.preflight]
}

resource "aws_internet_gateway" "own" {
  count  = var.create_vpc ? 1 : 0
  vpc_id = aws_vpc.own[0].id
  tags   = { Name = var.name }
}

locals {
  vpc_id              = var.create_vpc ? aws_vpc.own[0].id : var.vpc_id
  internet_gateway_id = var.create_vpc ? aws_internet_gateway.own[0].id : data.aws_internet_gateway.existing[0].id

  # A zone's place: its letter, a = 0 to g = 6. A zone that does not end in a to g is refused by variables.tf.
  letters = { a = 0, b = 1, c = 2, d = 3, e = 4, f = 5, g = 6 }
  place   = { for z in var.zones : z => lookup(local.letters, substr(z, length(z) - 1, 1), 0) }

  # Private: the first seven eighths of the block, one per zone letter. Public: thirty-seconds of the last eighth.
  private_cidrs = { for z, i in local.place : z => cidrsubnet(var.cidr, 3, i) }
  public_cidrs  = { for z, i in local.place : z => cidrsubnet(cidrsubnet(var.cidr, 3, 7), 5, i) }
}

resource "aws_subnet" "private" {
  for_each          = local.private_cidrs
  vpc_id            = local.vpc_id
  availability_zone = each.key
  cidr_block        = each.value
  tags = {
    Name                              = "${var.name}-private-${each.key}"
    "kubernetes.io/role/internal-elb" = "1"
  }

  depends_on = [terraform_data.preflight]
}

resource "aws_subnet" "public" {
  for_each                = local.public_cidrs
  vpc_id                  = local.vpc_id
  availability_zone       = each.key
  cidr_block              = each.value
  map_public_ip_on_launch = false
  tags = {
    Name                     = "${var.name}-public-${each.key}"
    "kubernetes.io/role/elb" = "1"
  }

  depends_on = [terraform_data.preflight]
}

resource "aws_route_table" "public" {
  vpc_id = local.vpc_id
  tags   = { Name = "${var.name}-public" }

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = local.internet_gateway_id
  }
}

resource "aws_route_table_association" "public" {
  for_each       = aws_subnet.public
  subnet_id      = each.value.id
  route_table_id = aws_route_table.public.id
}

# One NAT gateway, in the first host zone's public subnet: nodes pull images and reach AWS APIs through it.
# It does not move when zones change.
resource "aws_eip" "nat" {
  domain = "vpc"
  tags   = { Name = "${var.name}-nat" }
}

resource "aws_nat_gateway" "this" {
  allocation_id = aws_eip.nat.id
  subnet_id     = aws_subnet.public[local.host_zones[0]].id
  tags          = { Name = var.name }

  depends_on = [aws_route_table_association.public]
}

resource "aws_route_table" "private" {
  vpc_id = local.vpc_id
  tags   = { Name = "${var.name}-private" }

  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.this.id
  }
}

resource "aws_route_table_association" "private" {
  for_each       = aws_subnet.private
  subnet_id      = each.value.id
  route_table_id = aws_route_table.private.id
}
