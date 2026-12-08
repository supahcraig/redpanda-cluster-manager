# Terraform state of every Redpanda cluster, one prefix each (clusters/<name>).
resource "google_storage_bucket" "state" {
  name                        = "${var.project_id}-${var.name}-tfstate"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  versioning {
    enabled = true
  }

  depends_on = [terraform_data.preflight]
}

# Every node, of the system pool and of each Redpanda cluster's pool, runs as this account.
resource "google_service_account" "nodes" {
  account_id   = "${var.name}-nodes"
  display_name = "Cluster manager: GKE nodes"

  depends_on = [terraform_data.preflight]
}

# Logging and monitoring for the nodes, and pulling images (the control plane's among them)
# from Artifact Registry in this project.
resource "google_project_iam_member" "nodes" {
  for_each = toset(["roles/container.defaultNodeServiceAccount", "roles/artifactregistry.reader"])

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.nodes.email}"
}

# The control plane's identity. Its pod's Kubernetes service account
# (cluster-manager/cluster-manager) is allowed to act as it.
resource "google_service_account" "control_plane" {
  account_id   = "${var.name}-control-plane"
  display_name = "Cluster manager: control plane"

  depends_on = [terraform_data.preflight]
}

resource "google_service_account_iam_member" "workload_identity" {
  service_account_id = google_service_account.control_plane.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${var.project_id}.svc.id.goog[cluster-manager/cluster-manager]"

  depends_on = [google_container_cluster.host]
}

# What the control plane's Terraform runs need. These are the narrowest
# predefined roles believed to cover them; README.md says which the owner's
# first run confirmed.
locals {
  control_plane_roles = [
    "roles/container.clusterAdmin",   # node pools of the host cluster
    "roles/compute.instanceAdmin.v1", # reads reservations and instances; creating reservations is the custom role below
    "roles/compute.securityAdmin",    # firewall rules
  ]
}

# No predefined role short of roles/compute.admin lets an account create a
# reservation: roles/compute.instanceAdmin.v1 only reads them (checked with
# `gcloud iam roles describe` on 2026-12-08, after the first real bring-up was
# refused compute.reservations.create). This role holds just the reservation
# permissions.
resource "google_project_iam_custom_role" "reservations" {
  role_id     = "${replace(var.name, "-", "_")}_reservations"
  title       = "Cluster manager: capacity reservations"
  description = "Create, change and delete the capacity reservations of Redpanda clusters."
  permissions = [
    "compute.reservations.create",
    "compute.reservations.delete",
    "compute.reservations.get",
    "compute.reservations.list",
    "compute.reservations.resize",
    "compute.reservations.update",
  ]
}

resource "google_project_iam_member" "control_plane_reservations" {
  project = var.project_id
  role    = google_project_iam_custom_role.reservations.id
  member  = "serviceAccount:${google_service_account.control_plane.email}"
}

resource "google_project_iam_member" "control_plane" {
  for_each = toset(local.control_plane_roles)

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.control_plane.email}"
}

# A node pool names the node service account, so the control plane must be allowed to use that one account.
resource "google_service_account_iam_member" "use_node_account" {
  service_account_id = google_service_account.nodes.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.control_plane.email}"
}

resource "google_storage_bucket_iam_member" "state" {
  bucket = google_storage_bucket.state.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.control_plane.email}"
}
