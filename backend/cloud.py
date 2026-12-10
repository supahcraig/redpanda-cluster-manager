"""The one cloud change that is not made by Terraform: deleting a specific machine of a node pool.

Shrinking a pool through Terraform lets GKE choose which machine goes, and it could choose one that runs a
broker. Deleting the instance through its managed instance group removes that machine and lowers the group's
size with it.
"""
import asyncio
import functools

API = "https://compute.googleapis.com/compute/v1"
SCOPE = "https://www.googleapis.com/auth/cloud-platform"


def manager_of(instance, project, zone, node):
    """The instance group manager that owns a machine, as a path under the Compute API."""
    for item in instance.get("metadata", {}).get("items", []):
        if item.get("key") == "created-by" and "instanceGroupManagers" in item.get("value", ""):
            return item["value"]
    # GKE names a pool's machines <group base>-<suffix> and the group <group base>-grp.
    return f"projects/{project}/zones/{zone}/instanceGroupManagers/{node.rsplit('-', 1)[0]}-grp"


def _reason(reply):
    try:
        return reply.json()["error"]["message"]
    except Exception:
        return (reply.text or "")[:300]


class Cloud:
    """GCP, as the control plane's own service account (Workload Identity)."""

    def __init__(self, session=None):
        self._session = session

    def _http(self):
        if self._session is None:
            import google.auth
            from google.auth.transport.requests import AuthorizedSession
            credentials, _ = google.auth.default(scopes=[SCOPE])
            self._session = AuthorizedSession(credentials)
        return self._session

    async def delete_node(self, project, zone, node, emit):
        await asyncio.get_running_loop().run_in_executor(None, functools.partial(self._delete, project, zone, node, emit))

    def _delete(self, project, zone, node, emit):
        http, zone_url = self._http(), f"{API}/projects/{project}/zones/{zone}"
        found = http.get(f"{zone_url}/instances/{node}", timeout=60)
        if found.status_code == 404:
            emit(f"{node} no longer exists")
            return
        if found.status_code >= 300:
            raise RuntimeError(f"could not read machine {node}: {found.status_code} {_reason(found)}")
        group = manager_of(found.json(), project, zone, node)
        instance = f"https://www.googleapis.com/compute/v1/projects/{project}/zones/{zone}/instances/{node}"
        reply = http.post(f"{API}/{group}/deleteInstances", json={"instances": [instance]}, timeout=60)
        if reply.status_code >= 300:
            raise RuntimeError(f"could not delete machine {node}: {reply.status_code} {_reason(reply)}")
        emit(f"{node}: deletion requested from {group.rsplit('/', 1)[-1]}; the group shrinks by one")
