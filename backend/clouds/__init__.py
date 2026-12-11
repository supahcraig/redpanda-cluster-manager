"""The cloud this install manages, chosen once from CM_CLOUD."""
from clouds.base import Cloud

_cloud = None


def get_cloud() -> Cloud:
    global _cloud
    if _cloud is None:
        from config import get_settings
        name = get_settings().cloud
        if name == "gcp":
            from clouds.gcp import Gcp
            _cloud = Gcp()
        elif name == "aws":
            from clouds.aws import Aws, Ec2, FixtureEc2
            settings = get_settings()
            _cloud = Aws(FixtureEc2() if settings.fake else Ec2(settings.region), settings.machine_family_list)
        else:
            raise ValueError(f"CM_CLOUD must be gcp or aws, got {name!r}")
    return _cloud


def set_cloud(cloud):
    """Replace the cloud (tests), or pass None to build it again from the settings."""
    global _cloud
    _cloud = cloud
