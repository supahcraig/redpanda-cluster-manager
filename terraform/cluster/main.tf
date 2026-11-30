locals {
  prefix = "cm-${var.cluster_name}"
  vcpus  = tonumber(regex("^n2d-standard-([0-9]+)$", var.machine_type)[0])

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
      condition     = startswith(var.zone, "${var.region}-")
      error_message = "zone ${var.zone} is not in region ${var.region}."
    }
  }
}

# Reserve the brokers' machines before the pool asks for them. A reservation is
# all-or-nothing and answers in seconds, so a zone without capacity fails the
# apply here and nothing else is created. A reservation bills from creation.
resource "google_compute_reservation" "brokers" {
  name = "${local.prefix}-brokers"
  zone = var.zone

  # Only VMs that name this reservation can use it.
  specific_reservation_required = true

  specific_reservation {
    count = var.broker_count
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

# One broker per node, in this cluster's own pool of the host cluster.
resource "google_container_node_pool" "brokers" {
  name       = local.prefix
  cluster    = var.host_cluster
  location   = var.host_cluster_location
  node_count = var.broker_count

  # The brokers' zone can differ from the host control plane's zone.
  node_locations = [var.zone]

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
      values                   = [google_compute_reservation.brokers.name]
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
}

# Clients reach the brokers on their nodes' internal IPs at this cluster's Kafka
# NodePort, and scrape metrics from the broker pods' admin port.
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
