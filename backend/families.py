"""The machine families brokers may be placed on. The names are kept in the database; the cloud object holds
the same list in memory, and what each family's sizes have is always read from the cloud."""
from sqlalchemy import select

import database
from clouds import get_cloud
from config import get_settings
from models import Flag, MachineFamily

SEEDED = "families_seeded"


def editable():
    return hasattr(get_cloud(), "families")


async def names(db):
    return list((await db.execute(select(MachineFamily.name).order_by(MachineFamily.added_at, MachineFamily.name))).scalars())


async def seed():
    """At start-up: the first time, take the install's families; every time, give the cloud the saved list."""
    if not editable():
        return
    async with database.SessionLocal() as db:
        if await db.get(Flag, SEEDED) is None:
            have = set(await names(db))
            for name in get_settings().machine_family_list:
                if name not in have:
                    db.add(MachineFamily(name=name))
                    await db.flush()      # one at a time, so added_at keeps the order they were given in
            db.add(Flag(name=SEEDED))
            await db.commit()
        get_cloud().families = await names(db)
