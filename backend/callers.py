"""API callers: private ranges allowed to call this API, through one internal load balancer the app keeps.

The app is told which ranges may call it and knows nothing about who they are. While there is at least one
caller the load balancer exists and admits exactly their ranges; with none it does not exist.
"""
import ipaddress
import logging

from sqlalchemy import select

import render
from clouds import get_cloud
from kube import own_namespace
from models import ApiCaller

logger = logging.getLogger(__name__)


class CallerError(ValueError):
    pass


def check_name(text):
    name = (text or "").strip()
    if not name or len(name) > 40 or "/" in name:
        raise CallerError("a caller needs a name of 1 to 40 characters, without a slash")
    return name


def check_cidr(text):
    """A private caller range as the load balancer takes it: IPv4, written as its network address, never everyone."""
    text = (text or "").strip()
    if "/" not in text:
        raise CallerError(f"{text or 'nothing'} is not a valid range: give a prefix length, for example 10.1.0.0/16, or /32 for one address")
    try:
        loose = ipaddress.ip_network(text, strict=False)
    except ValueError:
        raise CallerError(f"{text} is not a valid range, for example 10.1.0.0/16") from None
    if loose.version != 4:
        raise CallerError(f"{text} is not an IPv4 range; the load balancer takes IPv4 ranges only")
    if loose.prefixlen == 0:
        raise CallerError("a /0 range would open the API to every address, and the API has no login")
    if str(loose) != text:
        raise CallerError(f"{text} has address bits set beyond its prefix; did you mean {loose}?")
    return text


async def listed(db):
    return list((await db.execute(select(ApiCaller).order_by(ApiCaller.name))).scalars())


async def sync(kube, db):
    """Make the load balancer admit exactly the stored callers: created with the first, removed with the last."""
    cidrs = [c.cidr for c in await listed(db)]
    service = render.api_service(cidrs, get_cloud().internal_lb_annotations)
    await kube.apply_api_service(own_namespace(), service)


async def view(kube, db, error=None):
    """The callers, and the load balancer as it is now. `applied` is false while the two disagree, which matters
    most after a failed remove: the list no longer shows a range the address still admits."""
    callers = await listed(db)
    wanted = sorted({c.cidr for c in callers})
    out = {"callers": [{"name": c.name, "cidr": c.cidr, "added_at": c.added_at.isoformat()} for c in callers]}
    try:
        live = await kube.api_service(own_namespace())
    except Exception as e:
        return {**out, "address": None, "state": "unknown", "applied": False, "live_ranges": None,
                "error": error or f"the load balancer could not be read: {e}"}
    address = live["address"]
    return {**out,
            "address": f"http://{address}" if address else None,
            "state": "none" if not live["exists"] else "ready" if address else "assigning",
            "applied": sorted(live["ranges"]) == wanted,
            "live_ranges": sorted(live["ranges"]),
            "error": error}
