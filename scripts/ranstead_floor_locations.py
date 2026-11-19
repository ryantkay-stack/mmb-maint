"""One-off location changes for The Ranstead.

1. On floors 2 to 12, create a location "Elevator Lobby/Hallway" (type Common area) on each floor,
   and move the "Hallway HVAC unit" assets on those floors into it. The asset names do not change.
2. Remove the assets named "Trash chute" (any floor, any capitals) and create a location "Trash Chute"
   on the same floor in their place. An asset that is used by a work order, a PM schedule or
   another asset is not removed. It is listed in the output so you can decide what to do with it.

Safe to run more than once: a second run finds the locations already there and changes nothing else.

Run it with the program closed. It uses the same database rules as ranstead_data_changes.py:
on the Windows program it finds %LOCALAPPDATA%\\MMB Maint by itself. Use --database PATH to point it elsewhere.

    python scripts\\ranstead_floor_locations.py --dry-run
    python scripts\\ranstead_floor_locations.py

"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import func, or_, select  # noqa: E402

from app import create_app  # noqa: E402
from app.models import Asset, Floor, Location, PMSchedule, WorkOrder  # noqa: E402
from ranstead_data_changes import choose_database  # noqa: E402

LOBBY = "Elevator Lobby/Hallway"
LOBBY_TYPE = "Common area"
HALLWAY_HVAC_PREFIX = "Hallway HVAC unit"
TRASH_ASSET_PREFIX = "trash chute"
TRASH_LOCATION = "Trash Chute"
TRASH_LOCATION_TYPE = "Other"
FIRST_FLOOR, LAST_FLOOR = 2, 12


def _in_use(db, asset: Asset) -> list[str]:
    """Plain reasons this asset must stay, or an empty list if it can be removed."""
    reasons = []
    wo_count = db.scalar(select(func.count()).select_from(WorkOrder).where(
        or_(WorkOrder.asset_id == asset.id, WorkOrder.assets.any(Asset.id == asset.id))))
    if wo_count:
        reasons.append(f"{wo_count} work order(s)")
    pm_count = db.scalar(select(func.count()).select_from(PMSchedule).where(
        or_(PMSchedule.asset_id == asset.id, PMSchedule.assets.any(Asset.id == asset.id))))
    if pm_count:
        reasons.append(f"{pm_count} PM schedule(s)")
    children = db.scalar(select(func.count()).select_from(Asset).where(Asset.parent_asset_id == asset.id))
    if children:
        reasons.append(f"{children} asset(s) under it")
    return reasons


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="Report what would change, change nothing.")
    parser.add_argument("--database", help="Path to the database file to change.")
    args = parser.parse_args()

    label = choose_database(args.database)
    app = create_app()
    print(f"Database: {app.config['DATABASE_URL']}")
    print(f"  ({label})")

    with app.app_context(), app.extensions["session_factory"]() as db:
        floors = list(db.scalars(
            select(Floor).where(Floor.level >= FIRST_FLOOR, Floor.level <= LAST_FLOOR, Floor.active.is_(True))
            .order_by(Floor.level)))
        if not floors:
            print(f"No active floors {FIRST_FLOOR} to {LAST_FLOOR} in this database, so there is nothing to change.")
            print("This is probably not the database the program uses. Check the Database line above.")
            sys.exit(1)
        floor_ids = {f.id for f in floors}

        hallway = [a for a in db.scalars(select(Asset).where(Asset.name.like(f"{HALLWAY_HVAC_PREFIX}%"))
                                         .order_by(Asset.name))
                   if a.floor_id in floor_ids]
        trash = [a for a in db.scalars(select(Asset).order_by(Asset.name))
                 if a.name.lower().startswith(TRASH_ASSET_PREFIX)]

        lobby_by_floor = {}
        new_lobbies = []
        for f in floors:
            existing = db.scalar(select(Location).where(Location.floor_id == f.id, Location.name == LOBBY))
            if existing is None:
                new_lobbies.append(f)
            lobby_by_floor[f.id] = existing

        removable, kept = [], []
        for a in trash:
            reasons = _in_use(db, a)
            if reasons:
                kept.append((a, reasons))
            else:
                removable.append(a)
        trash_floor_ids = {a.floor_id for a in trash if a.floor_id}
        new_trash_floor_ids = [
            fid for fid in trash_floor_ids
            if db.scalar(select(Location).where(Location.floor_id == fid, Location.name == TRASH_LOCATION)) is None]

        to_move = [a for a in hallway if a.location_id is None or a.location.name != LOBBY]

        print(f"Floors found: {len(floors)} ({floors[0].name} to {floors[-1].name}).")
        print(f"'{LOBBY}' locations to create: {len(new_lobbies)}.")
        print(f"Hallway HVAC assets to move into it: {len(to_move)} of {len(hallway)}.")
        for a in to_move[:3]:
            print(f"  {a.name}")
        if len(to_move) > 3:
            print("  ...")
        print(f"'{TRASH_LOCATION}' locations to create: {len(new_trash_floor_ids)}.")
        print(f"Trash chute assets to remove: {len(removable)}.")
        for a in removable[:3]:
            print(f"  {a.name}")
        if len(removable) > 3:
            print("  ...")
        if kept:
            print(f"Trash chute assets kept because they are in use: {len(kept)}.")
            for a, reasons in kept:
                print(f"  {a.name}: {', '.join(reasons)}")
        if args.dry_run:
            print("Dry run: nothing was changed.")
            return

        for f in new_lobbies:
            lobby = Location(property_id=f.property_id, floor_id=f.id, name=LOBBY, location_type=LOBBY_TYPE,
                             active=True)
            db.add(lobby)
            db.flush()
            lobby_by_floor[f.id] = lobby
        for a in to_move:
            a.location_id = lobby_by_floor[a.floor_id].id

        trash_by_floor = {}
        for a in trash:
            if a.floor_id is None:
                continue
            if a.floor_id not in trash_by_floor:
                loc = db.scalar(select(Location).where(Location.floor_id == a.floor_id,
                                                       Location.name == TRASH_LOCATION))
                if loc is None:
                    loc = Location(property_id=a.property_id, floor_id=a.floor_id, name=TRASH_LOCATION,
                                   location_type=TRASH_LOCATION_TYPE, active=True)
                    db.add(loc)
                    db.flush()
                trash_by_floor[a.floor_id] = loc
        for a in removable:
            db.delete(a)
        db.commit()
        print("Done. Changes are saved.")


if __name__ == "__main__":
    main()
