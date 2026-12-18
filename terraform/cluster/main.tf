locals {
  prefix = "cm-${var.cluster_name}"

  # The brokers are spread evenly; the preflight check refuses a count that does not divide.
  brokers_per_zone = floor(var.broker_count / length(var.zones))

  # One reservation per zone, all with this name: a node pool over several zones consumes a specific
  # reservation only if one of exactly the same name and machine properties exists in each of its zones.
  # Source: https://docs.cloud.google.com/kubernetes-engine/docs/how-to/consuming-reservations, read 2026-12-18.
  reservation_name = "${local.prefix}-brokers"
  vcpus            = tonumber(regex("^n2d-standard-([0-9]+)$", var.machine_type)[0])

  # Allowed local SSD counts per N2D machine size.
  # Source: https://docs.cloud.google.com/compute/docs/disks/local-ssd, read 2026-11-23.
  # backend/shapes.py carries the same table; change both together.
  allowed_disks = {
    "2"   = [1, 2, 4, 8, 16, 24]
    "4"   = [1, 2, 4, 8, 16, 24]
    "8"   = [1, 2, 4, 8, 16, 24]
    "16"  = [1, 2, 4, 8, 16, 24]
    "32"  = [2, 4, 8, 16, 24]
    "48"  = [2, 4, 8, 16, 24]
    "64"  = [4, 8, 16, 24]
    "80"  = [4, 8, 16, 24]
    "96"  = [8, 16, 24]
    "128" = [8, 16, 24]
    "224" = [8, 16, 24]
  }
  allowed_for_machine = lookup(local.allowed_disks, tostring(local.vcpus), [])
}

# Checks that involve more than one variable. They fail the plan, before any API call.
resource "terraform_data" "preflight" {
  lifecycle {
    precondition {
      condition     = contains(local.allowed_for_machine, var.local_ssd_count)
      error_message = "${var.machine_type} does not offer ${var.local_ssd_count} local SSD disks. Allowed counts: ${join(", ", local.allowed_for_machine)}."
    }
    precondition {
      condition     = alltrue([for z in var.zones : startswith(z, "${var.region}-")])
      error_message = "zone ${join(", ", [for z in var.zones : z if !startswith(z, "${var.region}-")])} is not in region ${var.region}."
    }
    precondition {
      condition     = var.broker_count % length(var.zones) == 0
      error_message = "broker_count ${var.broker_count} cannot be spread evenly over ${length(var.zones)} zones: it must be a multiple of ${length(var.zones)}."
    }
  }
}

# Reserve the brokers' machines before the pool asks for them, in each zone. A
# reservation is all-or-nothing and answers in seconds, so a zone without capacity
# fails the apply here and nothing else is created. A reservation bills from creation.
resource "google_compute_reservation" "brokers" {
  for_each = toset(var.zones)

  name = local.reservation_name
  zone = each.key

  # Only VMs that name this reservation can use it.
  specific_reservation_required = true

  specific_reservation {
    count = local.brokers_per_zone
    instance_properties {
      machine_type = var.machine_type
      dynamic "local_ssds" {
        for_each = range(var.local_ssd_count)
        content {
          disk_size_gb = 375
          interface    = "NVME"
        }
      }
    }
  }

  depends_on = [terraform_data.preflight]
}

# One broker per node, in this cluster's own pool of the host cluster: one pool over
# all the cluster's zones, so its label, taint and network tag are on every broker node.
resource "google_container_node_pool" "brokers" {
  name     = local.prefix
  cluster  = var.host_cluster
  location = var.host_cluster_location
  # Per zone: a node pool's node_count is the number of nodes in each of its zones' instance groups.
  node_count = local.brokers_per_zone

  # The brokers' zones can differ from the host control plane's zone.
  node_locations = var.zones

  node_config {
    machine_type    = var.machine_type
    service_account = var.node_service_account
    tags            = [local.prefix]
    labels          = { "cluster-manager/cluster" = var.cluster_name }
    resource_labels = { "cluster-manager-cluster" = var.cluster_name }
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]

    # Only this cluster's brokers tolerate it.
    taint {
      key    = "cluster-manager/cluster"
      value  = var.cluster_name
      effect = "NO_SCHEDULE"
    }

    reservation_affinity {
      consume_reservation_type = "SPECIFIC_RESERVATION"
      key                      = "compute.googleapis.com/reservation-name"
      values                   = [local.reservation_name]
    }

    # Raw NVMe block devices; csi-driver-lvm stripes them into one volume.
    local_nvme_ssd_block_config {
      local_ssd_count = var.local_ssd_count
    }
  }

  # A replaced or repaired node comes back with empty local SSDs, so neither may
  # happen on its own. Upgrades are blocked by the host cluster's maintenance
  # exclusion; auto_upgrade stays on because the host is in a release channel.
  management {
    auto_upgrade = true
    auto_repair  = false
  }

  # The reservations are named, not referenced, above; the pool must still wait for every one of them.
  depends_on = [google_compute_reservation.brokers]
}

# Clients reach the brokers on their nodes' internal IPs at this cluster's Kafka
# NodePort, and scrape metrics from the broker pods' admin port. The network tag
# is on every node of the pool, so one rule covers the brokers in every zone.
resource "google_compute_firewall" "clients" {
  count = length(var.client_cidrs) > 0 ? 1 : 0

  name          = "${local.prefix}-clients"
  network       = var.vpc_id
  direction     = "INGRESS"
  source_ranges = var.client_cidrs
  target_tags   = [local.prefix]

  allow {
    protocol = "tcp"
    ports    = [tostring(var.kafka_nodeport), "9644"]
  }

  # Nothing is created in a zone that has no capacity.
  depends_on = [google_compute_reservation.brokers]
}
