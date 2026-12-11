locals {
  # One version for the build, the push and this apply: the VERSION file, unless image_tag overrides it.
  image_tag = coalesce(var.image_tag, trimspace(file("${path.module}/../../VERSION")))
  image     = "${var.image_repository}:${local.image_tag}"

  # Every Redpanda cluster's node pool is tainted with this key, so pods without
  # the toleration land on the system pool, and the storage driver needs it to
  # run on broker nodes.
  broker_toleration = [{
    key      = "cluster-manager/cluster"
    operator = "Exists"
    effect   = "NoSchedule"
  }]
}

# Prometheus and Grafana for every Redpanda cluster in the host, and the
# ServiceMonitor CRD each Redpanda resource needs.
resource "helm_release" "kube_prometheus_stack" {
  name             = "kube-prometheus-stack"
  repository       = "https://prometheus-community.github.io/helm-charts"
  chart            = "kube-prometheus-stack"
  version          = var.kube_prometheus_stack_chart_version
  namespace        = "monitoring"
  create_namespace = true
  timeout          = 900

  values = [yamlencode({
    prometheus = {
      prometheusSpec = {
        # Scrape every namespace's ServiceMonitor and PodMonitor, not only this release's own.
        serviceMonitorSelectorNilUsesHelmValues = false
        podMonitorSelectorNilUsesHelmValues     = false
        # Everything scraped in a namespace cm-<name> gets the label cluster="<name>". Redpanda's dashboard
        # selects a cluster by that label, and the chart's ServiceMonitor cannot add it itself.
        scrapeClasses = [{
          name    = "default"
          default = true
          relabelings = [{
            sourceLabels = ["__meta_kubernetes_namespace"]
            regex        = "cm-(.+)"
            targetLabel  = "cluster"
            replacement  = "$1"
          }]
        }]
      }
    }
    grafana = {
      # No login, as the UI has none: whoever can reach Grafana is an admin. Reaching it is what is
      # controlled, by loadBalancerSourceRanges below or by a port-forward. No password is stored.
      "grafana.ini" = {
        auth             = { disable_login_form = true }
        "auth.anonymous" = { enabled = true, org_role = "Admin" }
      }
      service = local.exposed ? {
        type                     = "LoadBalancer"
        loadBalancerIP           = google_compute_address.grafana[0].address
        loadBalancerSourceRanges = local.ui_cidrs
        } : {
        type                     = "ClusterIP"
        loadBalancerIP           = ""
        loadBalancerSourceRanges = []
      }
    }
  })]
}

# Redpanda's own dashboard. Grafana's sidecar loads any ConfigMap with this label, from any namespace.
resource "kubernetes_config_map_v1" "redpanda_dashboards" {
  metadata {
    name      = "redpanda-dashboards"
    namespace = helm_release.kube_prometheus_stack.namespace
    labels    = { grafana_dashboard = "1" }
  }
  data = {
    "redpanda-ops.json" = file("${path.module}/dashboards/redpanda-ops.json")
  }
}

# The operator has RBAC for cert-manager resources and the GKE guide installs
# cert-manager before it, so it is installed even though TLS is off.
resource "helm_release" "cert_manager" {
  name             = "cert-manager"
  repository       = "https://charts.jetstack.io"
  chart            = "cert-manager"
  version          = var.cert_manager_chart_version
  namespace        = "cert-manager"
  create_namespace = true

  values = [yamlencode({
    crds = { enabled = true }
  })]
}

resource "helm_release" "csi_driver_lvm" {
  name             = "csi-driver-lvm"
  repository       = "https://helm.metal-stack.io"
  chart            = "csi-driver-lvm"
  version          = var.csi_driver_lvm_chart_version
  namespace        = "csi-driver-lvm"
  create_namespace = true

  values = [yamlencode({
    lvm = { devicePattern = var.lvm_device_pattern }
    # Chart 0.6.0 renders PodSecurityPolicy objects by default; that API was removed in Kubernetes 1.25.
    rbac = { pspEnabled = false }
    tolerations = {
      plugin      = local.broker_toleration
      provisioner = local.broker_toleration
    }
  })]
}

# One striped XFS volume across all of a node's local SSDs, as in the GKE guide.
# backend/render.py names this class.
resource "kubernetes_storage_class_v1" "striped_xfs" {
  metadata {
    name = "csi-driver-lvm-striped-xfs"
  }

  storage_provisioner    = "lvm.csi.metal-stack.io"
  reclaim_policy         = "Delete"
  volume_binding_mode    = "WaitForFirstConsumer"
  allow_volume_expansion = true

  parameters = {
    type                        = "striped"
    "csi.storage.k8s.io/fstype" = "xfs"
    mkfsParams                  = "-i nrext64=0 -m rmapbt=0"
  }

  depends_on = [helm_release.csi_driver_lvm]
}

# One operator for every Redpanda cluster: cluster scope is the chart's default
# and is what lets it manage Redpanda resources in many namespaces.
resource "helm_release" "redpanda_operator" {
  name             = "redpanda-controller"
  repository       = "https://charts.redpanda.com"
  chart            = "operator"
  version          = var.operator_chart_version
  namespace        = "redpanda-operator"
  create_namespace = true
  wait_for_jobs    = true

  values = [yamlencode({
    crds = { enabled = true }
  })]

  depends_on = [
    helm_release.cert_manager,
    helm_release.kube_prometheus_stack,
  ]
}

# The control plane itself.
resource "helm_release" "cluster_manager" {
  name             = "cluster-manager"
  chart            = "${path.module}/../../charts/cluster-manager"
  namespace        = "cluster-manager"
  create_namespace = true

  values = [yamlencode({
    image             = local.image
    gcpServiceAccount = local.install.control_plane_service_account
    service = {
      allowedCIDRs   = local.ui_cidrs
      loadBalancerIP = local.exposed ? google_compute_address.ui[0].address : ""
    }
    settings = {
      CM_PROJECT_ID            = local.install.project_id
      CM_REGION                = local.install.region
      CM_ZONES                 = join(",", local.install.zones)
      CM_VPC_ID                = local.install.vpc_id
      CM_HOST_CLUSTER          = local.install.cluster_name
      CM_HOST_CLUSTER_LOCATION = local.install.cluster_location
      CM_STATE_BUCKET          = local.install.state_bucket
      CM_NODE_SERVICE_ACCOUNT  = local.install.node_service_account
      CM_REDPANDA_VERSIONS     = join(",", var.redpanda_versions)
      CM_DEFAULT_CLIENT_CIDRS  = join(",", local.install.default_client_cidrs)
      CM_CHART_VERSION         = var.operator_chart_version
      CM_GRAFANA_URL           = local.grafana_url
      CM_UI_ADDRESS            = local.exposed ? google_compute_address.ui[0].address : ""
      CM_UI_ALLOWED_CIDRS      = join(",", local.ui_cidrs)
    }
  })]

  depends_on = [
    helm_release.redpanda_operator,
    kubernetes_storage_class_v1.striped_xfs,
  ]
}
