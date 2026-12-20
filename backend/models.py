from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

STATES = ("defined", "building", "running", "changing", "stopping", "failed", "deleting")
BUSY_STATES = ("building", "changing", "stopping", "deleting")


def now():
    """Naive UTC, as SQLite stores it. The frontend appends 'Z'."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Cluster(Base):
    __tablename__ = "clusters"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(20), unique=True)
    definition: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(16), default="defined")
    kafka_nodeport: Mapped[int] = mapped_column(Integer, unique=True)
    # The zones the cluster's machines are in: recorded before Terraform runs, so a retry returns to them, and
    # emptied once everything there is released. One zone or three.
    zones: Mapped[list | None] = mapped_column(JSON, nullable=True, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Operation(Base):
    __tablename__ = "operations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cluster_id: Mapped[int] = mapped_column(Integer, index=True)   # no FK: history outlives nothing, rows go with the cluster
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="running")   # running, done, failed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    done_state: Mapped[str] = mapped_column(String(16))
    # What was asked for (a broker count, a flag) and what its steps remembered. Kept for a retry.
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Step(Base):
    __tablename__ = "steps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    operation_id: Mapped[int] = mapped_column(ForeignKey("operations.id"), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), default="pending")   # pending, running, done, failed
    output: Mapped[str] = mapped_column(Text, default="")


class MachineFamily(Base):
    """A machine family brokers may be placed on (AWS). What its sizes have is read from the cloud, not kept here."""
    __tablename__ = "machine_families"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ApiCaller(Base):
    """A tool allowed to call this API through the internal load balancer the app keeps: a name for the user,
    and the private ranges it calls from."""
    __tablename__ = "api_callers"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    ranges: Mapped[list["ApiCallerRange"]] = relationship(
        lazy="selectin", order_by="ApiCallerRange.id", cascade="all, delete-orphan")


class ApiCallerRange(Base):
    """One range a caller calls from. A range belongs to one caller only."""
    __tablename__ = "api_caller_ranges"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cidr: Mapped[str] = mapped_column(String(18), unique=True)
    caller_name: Mapped[str] = mapped_column(ForeignKey("api_callers.name"), index=True)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Flag(Base):
    """Things the app has done once and must not do again."""
    __tablename__ = "flags"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
