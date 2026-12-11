# State is one object per Redpanda cluster. The control plane passes -backend-config for the bucket,
# key=clusters/<name>/terraform.tfstate and the region. There is no state lock: the engine runs one
# operation per cluster at a time and there is one control plane pod (see docs/aws-design.md).
terraform {
  backend "s3" {}
}
