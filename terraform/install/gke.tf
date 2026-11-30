# The host cluster: the control plane runs here, and every Redpanda cluster is a
# node pool and a namespace of it. Settings below each answer an error met when
# redpanda-gke's cluster was first applied on 2026-11-24.
resource "google_container_cluster" "host" {
  name     = var.name
  location = var.zone # zonal control plane; node pools can sit in other zones of the region

  network    = local.vpc_id
  subnetwork = google_compute_subnetwork.host.id

  ip_allocation_policy {
    cluster_secondary_range_name  = "${var.name}-pods"
    services_secondary_range_name = "${var.name}-services"
  }

  private_cluster_config {
    enable_private_nodes = true
  }

  # Reach the control plane through its DNS-based endpoint, which is authorised
  # by IAM. The IP endpoints are off.
  control_plane_endpoints_config {
    dns_endpoint_config {
      allow_external_traffic = true
    }
    ip_endpoints_config {
      enabled = false
    }
  }

  # The control plane's pod acts as a GCP service account through Workload Identity.
  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }

  # GKE no longer lets a new cluster stay out of a release channel. Nodes are
  # kept from upgrading on their own by the maintenance exclusion below: a
  # replaced broker node comes back with empty local SSDs.
  release_channel {
    channel = var.release_channel
  }

  maintenance_policy {
    # The provider requires a window alongside an exclusion; GKE wants at least
    # 48 hours of window in any 32 days. Only control-plane patch upgrades use it.
    recurring_window {
      start_time = "2026-11-28T08:00:00Z"
      end_time   = "2026-11-28T16:00:00Z"
      recurrence = "FREQ=WEEKLY;BYDAY=SA,SU"
    }
    maintenance_exclusion {
      exclusion_name = "no-node-upgrades"
      start_time     = var.upgrade_exclusion_start
      exclusion_options {
        scope             = "NO_MINOR_OR_NODE_UPGRADES"
        end_time_behavior = "UNTIL_END_OF_SUPPORT"
      }
    }
  }

  # No default pool. GKE creates a one-node default pool and Terraform removes
  # it straight away; the STABLE channel's default version does not yet accept
  # initial_node_count = 0, so the provider's deprecation warning is expected.
  remove_default_node_pool = true
  initial_node_count       = 1

  deletion_protection = false
}

resource "google_container_node_pool" "system" {
  name       = "system"
  cluster    = google_container_cluster.host.name
  location   = var.zone
  node_count = var.system_node_count

  node_config {
    machine_type    = var.system_machine_type
    service_account = google_service_account.nodes.email
    labels          = { "node-pool" = "system" }
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]

    workload_metadata_config {
      mode = "GKE_METADATA"
    }
  }
}
