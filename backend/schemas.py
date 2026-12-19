"""The cluster definition: what a user asks for."""
import ipaddress
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from clouds import get_cloud
from clouds.base import DefinitionError

NAME_RE = re.compile(r"^[a-z]([a-z0-9-]{0,18}[a-z0-9])?$")  # at most 20: node pools are cm-<name>, limit 40
ANY_ZONE = "any"
ZONES_PER_SPREAD = 3     # a cluster is in one zone or in three: never two
ZONE_RULE = "a cluster is in exactly one zone, or exactly three different zones: give one zone, 'any', or three zones."


class ClusterDefinition(BaseModel):
    name: str
    machine_type: str
    brokers: int = Field(ge=1)
    disks: Optional[int] = Field(default=None, ge=1)   # required where the cloud lets it be chosen (GCP)
    storage_type: Literal["local-nvme"] = "local-nvme"
    zones: list[str]
    redpanda_version: str = Field(min_length=1)
    client_cidrs: list[str] = []
    cluster_properties: dict[str, Any] = {}
    overrides: dict[str, Any] = {}
    cores: Optional[int] = Field(default=None, ge=1)
    memory_gi: Optional[int] = Field(default=None, ge=1)
    # What the machine type has, recorded by the server when the definition is saved (AWS). With it, an existing
    # cluster never depends on the cloud's catalogue being readable. Whatever a request puts here is replaced.
    machine: Optional[dict[str, Any]] = None

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        if not NAME_RE.match(v):
            raise ValueError("name must be 1 to 20 lower-case letters, digits or hyphens, starting with a letter")
        return v

    @field_validator("zones")
    @classmethod
    def _zones(cls, v):
        if v == [ANY_ZONE]:
            return v
        if len(v) not in (1, 3) or ANY_ZONE in v:
            raise ValueError(ZONE_RULE)
        if len(set(v)) != len(v):
            raise ValueError(f"{ZONE_RULE} A zone is listed twice: {', '.join(v)}.")
        for zone in v:
            if not get_cloud().zone_re.match(zone):
                raise ValueError(f"{zone!r} is not a zone name")
        return v

    @field_validator("client_cidrs")
    @classmethod
    def _cidrs(cls, v):
        for cidr in v:
            try:
                ipaddress.ip_network(cidr, strict=False)
            except ValueError:
                raise ValueError(f"{cidr} is not a CIDR range") from None
        return v

    @model_validator(mode="after")
    def _spread(self):
        if len(self.zones) == ZONES_PER_SPREAD and self.brokers % ZONES_PER_SPREAD:
            raise ValueError(f"{self.brokers} brokers cannot be spread evenly over three zones: "
                             "the broker count must be a multiple of 3")
        return self

    @model_validator(mode="after")
    def _shape(self):
        cloud = get_cloud()
        try:
            if self.disks is None:
                self.disks = cloud.fixed_disks(self.machine_type)
                if self.disks is None:
                    raise DefinitionError("disks is required: the number of local NVMe disks per broker")
            cloud.derive(self.machine_type, self.disks)
            self.machine = cloud.record(self.machine_type)
        except DefinitionError as e:
            raise ValueError(str(e)) from None
        return self

    @classmethod
    def stored(cls, data):
        """A definition as it was saved. It was checked then, and loading it must not ask the cloud anything."""
        return cls.model_construct(**data)

    def derived(self):
        return get_cloud().derive(self.machine_type, self.disks, recorded=self.machine)
