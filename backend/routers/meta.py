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
        "vpc_id": s.vpc_id,
        "host_cluster": s.host_cluster,
        "redpanda_versions": s.version_list,
        "default_client_cidrs": s.default_client_cidr_list,
    }
