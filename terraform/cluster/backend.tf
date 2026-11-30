# State is one object per Redpanda cluster. The control plane passes
# -backend-config=bucket=<state bucket> and -backend-config=prefix=clusters/<name>.
terraform {
  backend "gcs" {}
}
