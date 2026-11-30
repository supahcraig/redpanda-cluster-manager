# Either an existing VPC (only the resources below are added to it, and nothing
# already in it is read or changed) or a VPC of this install's own.
resource "google_compute_network" "own" {
  count = var.create_vpc ? 1 : 0

  name                    = "${var.name}-vpc"
  auto_create_subnetworks = false

  depends_on = [terraform_data.preflight]
}

locals {
  vpc_id = var.create_vpc ? google_compute_network.own[0].id : var.vpc_id
}

resource "google_compute_subnetwork" "host" {
  name                     = "${var.name}-subnet"
  region                   = var.region
  network                  = local.vpc_id
  ip_cidr_range            = var.subnet_cidr
  private_ip_google_access = true

  secondary_ip_range {
    range_name    = "${var.name}-pods"
    ip_cidr_range = var.pods_cidr
  }
  secondary_ip_range {
    range_name    = "${var.name}-services"
    ip_cidr_range = var.services_cidr
  }

  depends_on = [terraform_data.preflight]
}

resource "google_compute_router" "host" {
  name    = "${var.name}-router"
  region  = var.region
  network = local.vpc_id

  depends_on = [terraform_data.preflight]
}

# NAT for the new subnet only, so no other subnet's egress changes.
resource "google_compute_router_nat" "host" {
  name                               = "${var.name}-nat"
  region                             = var.region
  router                             = google_compute_router.host.name
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "LIST_OF_SUBNETWORKS"

  subnetwork {
    name                    = google_compute_subnetwork.host.id
    source_ip_ranges_to_nat = ["ALL_IP_RANGES"]
  }
}
