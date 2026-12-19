import asyncio

from fastapi import APIRouter

from clouds import get_cloud
from config import get_settings

router = APIRouter()


@router.get("/meta")
async def meta():
    s = get_settings()
    machines = await asyncio.to_thread(get_cloud().meta)     # on AWS this may read the EC2 API
    return {
        "cloud": get_cloud().name,
        **machines,
        "project_id": s.project_id,
        "region": s.region,
        "zones": s.zone_list,
        # A three-zone cluster is always in the install's three zones. reason: why not, if it cannot be.
        "three_zones": {"zones": s.zone_list if len(s.zone_list) == 3 else [],
                        "reason": await asyncio.to_thread(get_cloud().three_zones, s)},
        "vpc_id": s.vpc_id,
        "host_cluster": s.host_cluster,
        "redpanda_versions": s.version_list,
        "default_client_cidrs": s.default_client_cidr_list,
        # The control plane's own version: a release ("0.1.10"), a commit after one ("0.1.10+689fbf7"),
        # a build of your own ("...local"), or "dev" for one made outside those.
        "build": {"version": s.build_version, "commit": s.build_commit, "built": s.build_time},
    }
