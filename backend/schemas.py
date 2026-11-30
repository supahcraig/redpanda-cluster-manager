"""The cluster definition: what a user asks for."""
import ipaddress
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

import shapes

NAME_RE = re.compile(r"^[a-z]([a-z0-9-]{0,18}[a-z0-9])?$")  # at most 20: node pools are cm-<name>, limit 40
ZONE_RE = re.compile(r"^[a-z]+-[a-z]+[0-9]+-[a-z]$")
ANY_ZONE = "any"


class ClusterDefinition(BaseModel):
    name: str
    machine_type: str
    brokers: int = Field(ge=1)
    disks: int = Field(ge=1)
    storage_type: Literal["local-nvme"] = "local-nvme"
    zones: list[str]
    redpanda_version: str = Field(min_length=1)
    client_cidrs: list[str] = []
    cluster_properties: dict[str, Any] = {}
    overrides: dict[str, Any] = {}
    cores: Optional[int] = Field(default=None, ge=1)
    memory_gi: Optional[int] = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        if not NAME_RE.match(v):
            raise ValueError("name must be 1 to 20 lower-case letters, digits or hyphens, starting with a letter")
        return v

    @field_validator("zones")
    @classmethod
    def _zones(cls, v):
        if len(v) > 1:
            raise ValueError("multi-zone clusters are not supported yet: give exactly one zone")
        if len(v) != 1:
            raise ValueError("give exactly one zone, or 'any'")
        if v[0] != ANY_ZONE and not ZONE_RE.match(v[0]):
            raise ValueError(f"{v[0]!r} is not a zone name")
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
    def _shape(self):
        try:
            shapes.derive(self.machine_type, self.disks)
        except shapes.DefinitionError as e:
            raise ValueError(str(e)) from None
        return self

    def derived(self):
        return shapes.derive(self.machine_type, self.disks)
