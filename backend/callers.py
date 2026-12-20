"""API callers: tools allowed to call this API, through one internal load balancer the app keeps.

A caller is a name, for the user, and the private ranges it calls from. The name does not affect access: the
load balancer admits every caller's ranges. While there is at least one caller it exists; with none it does not.
"""
import ipaddress
import logging

from sqlalchemy import select

import render
from clouds import get_cloud
from kube import own_namespace
from models import ApiCaller, ApiCallerRange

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


def check_ranges(texts):
    """At least one range, each one checked; a range given twice counts once. The first bad one refuses them all."""
    ranges = []
    for text in texts or []:
        cidr = check_cidr(text)
        if cidr not in ranges:
            ranges.append(cidr)
    if not ranges:
        raise CallerError("a caller needs at least one range")
    return ranges


async def listed(db):
    return list((await db.execute(select(ApiCaller).order_by(ApiCaller.name))).scalars())


def all_ranges(callers):
    return [r.cidr for c in callers for r in c.ranges]


async def holder(db, cidr):
    """The caller holding a range, or None."""
    row = (await db.execute(select(ApiCallerRange).where(ApiCallerRange.cidr == cidr))).scalar_one_or_none()
    return row.caller_name if row else None


async def sync(kube, db):
    """Make the load balancer admit exactly the stored ranges: created with the first caller, removed with the last."""
    cidrs = all_ranges(await listed(db))
    service = render.api_service(cidrs, get_cloud().internal_lb_annotations)
    await kube.apply_api_service(own_namespace(), service)


async def view(kube, db, error=None):
    """The callers, and the load balancer as it is now. `applied` is false while the two disagree, which matters
    most after a failed remove: the list no longer shows a range the address still admits."""
    callers = await listed(db)
    wanted = sorted(set(all_ranges(callers)))
    out = {"callers": [{"name": c.name, "ranges": [r.cidr for r in c.ranges], "added_at": c.added_at.isoformat()}
                       for c in callers]}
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
