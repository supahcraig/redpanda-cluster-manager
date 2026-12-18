"""Settings, all from CM_* environment variables set by the Helm chart."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CM_")

    db_path: str = "/data/cluster_manager.db"
    cloud: str = "gcp"              # which cloud this install manages
    project_id: str = ""
    region: str = ""
    zones: str = ""                 # comma-separated zones of the region, in the order "any zone" tries them
    vpc_id: str = ""
    subnet_id: str = ""
    host_cluster: str = ""
    host_cluster_location: str = ""
    state_bucket: str = ""
    node_service_account: str = ""
    # AWS only
    machine_families: str = "m7gd,i4i"   # seeds the family list the first time the app starts
    subnet_ids: str = ""                 # zone=subnet-id pairs, comma-separated: the private subnet brokers use in each zone
    node_instance_profile: str = ""
    host_security_group: str = ""
    grafana_url: str = "http://localhost:3000"   # reached by port-forward, as the OMB UI's is
    redpanda_versions: str = "v26.3.1"
    ui_address: str = ""            # the reserved address the UI's load balancer uses; each Console gets a port on it
    ui_allowed_cidrs: str = ""      # comma-separated; who may reach the UI, Grafana and each Console. Empty: nothing is public
    rpk_timeout_s: float = 30       # an rpk command run from the UI is cut off after this
    default_client_cidrs: str = ""  # comma-separated; pre-fills a new cluster's client ranges
    chart_version: str = "26.3.1"   # the redpanda chart bundled with the pinned operator
    fake_delay_s: float = 0         # CM_FAKE only: how long the stand-in Terraform takes
    fake: bool = False              # CM_FAKE=1: no Terraform, no Kubernetes; for tests and local runs
    module_dir: str = "/app/terraform/cluster"
    work_root: str = "/data/work"
    broker_timeout_s: float = 1800
    pending_grace_s: float = 180
    node_timeout_s: float = 900
    volume_timeout_s: float = 300
    shutdown_grace_s: float = 840   # under the chart's terminationGracePeriodSeconds (900)
    drain_stall_s: float = 900      # a broker being drained that moves nothing for this long is reported as stuck
    poll_s: float = 5
    # What this image is: set in the image by its build (Dockerfile), never by the chart.
    build_version: str = "dev"
    build_commit: str = ""
    build_time: str = ""

    @property
    def zone_list(self):
        return [z.strip() for z in self.zones.split(",") if z.strip()]

    @property
    def machine_family_list(self):
        return [f.strip() for f in self.machine_families.split(",") if f.strip()]

    @property
    def default_client_cidr_list(self):
        return [c.strip() for c in self.default_client_cidrs.split(",") if c.strip()]

    @property
    def ui_allowed_cidr_list(self):
        return [c.strip() for c in self.ui_allowed_cidrs.split(",") if c.strip()]

    @property
    def version_list(self):
        return [v.strip() for v in self.redpanda_versions.split(",") if v.strip()]


def get_settings():
    return Settings()
