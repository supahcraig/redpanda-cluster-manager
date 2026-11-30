from fastapi import APIRouter

import shapes
from config import get_settings

router = APIRouter()


@router.get("/meta")
async def meta():
    s = get_settings()
    return {
        "machine_sizes": shapes.machine_sizes(),
        "allowed_disks": {str(size): list(shapes.allowed_disks(size)) for size in shapes.machine_sizes()},
        "disk_gb": shapes.GB_PER_DISK,
        "project_id": s.project_id,
        "region": s.region,
        "zones": s.zone_list,
        "vpc_id": s.vpc_id,
        "host_cluster": s.host_cluster,
        "redpanda_versions": s.version_list,
        "default_client_cidrs": s.default_client_cidr_list,
    }
