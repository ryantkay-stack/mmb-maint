"""One-off data changes for The Ranstead.

1. Rename assets whose name starts with "Split system" to "HVAC", keeping the unit in brackets:
   "Split system (Unit 201)" becomes "HVAC (Unit 201)".
2. Add a Dishwasher and a Washer/Dryer to every unit on floors 2 to 12:
   "Dishwasher (Unit 201)" and "Washer/Dryer (Unit 201)". The Washer/Dryer gets the asset type
   "W/D Combined", which is created here if the list does not have it yet. Washer/Dryer assets already
   added with another type are moved to W/D Combined.

Safe to run more than once: a second run changes nothing. Run a dry run first.

Run it with the program closed. On the Windows program it finds the database in
%LOCALAPPDATA%\\MMB Maint by itself. To point it at another database, use --database PATH.
The script prints which database it is using. If that is not the one the program shows, stop.

    .venv\\Scripts\\python scripts\\ranstead_data_changes.py --dry-run
    .venv\\Scripts\\python scripts\\ranstead_data_changes.py

"""
import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app import create_app, services  # noqa: E402
from app.models import Asset, Floor, LookupValue, Unit  # noqa: E402

RENAME_FROM = re.compile(r"^Split system\b")
RENAME_TO = "HVAC"
WD_TYPE = "W/D Combined"
ADD = [("Dishwasher", "Dishwasher"), ("Washer/Dryer", WD_TYPE)]  # (asset name, asset type)
FIRST_FLOOR, LAST_FLOOR = 2, 12


def choose_database(explicit: str | None) -> str:
    """Points the app at the right database. Returns a plain description of the choice."""
    if explicit:
        os.environ["DATABASE_URL"] = "sqlite:///" + Path(explicit).resolve().as_posix()
        return "given with --database"
    if os.environ.get("DATABASE_URL"):
        return "from DATABASE_URL"
    local = Path(os.environ.get("LOCALAPPDATA") or "") / "MMB Maint" / "mmb_maint.db"
    if os.name == "nt" and local.exists():
        os.environ["DATABASE_URL"] = "sqlite:///" + local.as_posix()
        return "the Windows program's data folder"
    return "the development database in the mmb-maint folder"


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
        renames = []
        for a in db.scalars(select(Asset).order_by(Asset.name)):
            if RENAME_FROM.match(a.name):
                new_name = RENAME_FROM.sub(RENAME_TO, a.name, count=1)
                if new_name != a.name:
                    renames.append((a, new_name))

        units = list(db.execute(
            select(Unit, Floor).join(Floor, Unit.floor_id == Floor.id)
            .where(Floor.level >= FIRST_FLOOR, Floor.level <= LAST_FLOOR, Unit.active.is_(True))
            .order_by(Floor.level, Unit.unit_number)).all())
        if not units:
            print("No active units on floors 2 to 12 in this database, so there is nothing to change.")
            print("This is probably not the database the program uses. Check the Database line above.")
            sys.exit(1)
        existing = {(a.unit_id, a.name) for a in db.scalars(select(Asset).where(Asset.unit_id.isnot(None)))}
        additions = []
        for unit, floor in units:
            for name, type_value in ADD:
                label = f"{name} (Unit {unit.unit_number})"
                if (unit.id, label) in existing:
                    continue
                additions.append((unit, floor, label, type_value))

        wd_type = services.get_lookup(db, "asset_type", WD_TYPE)
        needs_type = wd_type is None
        retype = [a for a in db.scalars(select(Asset).where(Asset.name.like("Washer/Dryer (Unit %")))
                  if wd_type is None or a.asset_type_id != wd_type.id]

        print(f"Asset type: {'create' if needs_type else 'already in the list'} '{WD_TYPE}'.")
        print(f"Washer/Dryer assets moved to '{WD_TYPE}': {len(retype)}.")
        print(f"Renames: {len(renames)} asset(s) starting with 'Split system' become 'HVAC'.")
        for a, new_name in renames[:5]:
            print(f"  {a.name}  ->  {new_name}")
        if len(renames) > 5:
            print("  ...")
        print(f"Additions: {len(additions)} asset(s) on {len(units)} unit(s) on floors "
              f"{FIRST_FLOOR} to {LAST_FLOOR}.")
        for _unit, _floor, label, _type in additions[:4]:
            print(f"  new: {label}")
        if args.dry_run:
            print("Dry run: nothing was changed.")
            return

        if needs_type:
            order = len(services.lookup_options(db, "asset_type", include_inactive=True)) + 1
            wd_type = LookupValue(list_name="asset_type", value=WD_TYPE, sort_order=order)
            db.add(wd_type)
            db.flush()
        for a, new_name in renames:
            a.name = new_name
        for a in retype:
            a.asset_type_id = wd_type.id
        for unit, floor, label, type_value in additions:
            asset_type = wd_type if type_value == WD_TYPE else services.get_lookup(db, "asset_type", type_value)
            db.add(Asset(property_id=unit.property_id, building_id=floor.building_id, floor_id=floor.id,
                         unit_id=unit.id, asset_type_id=asset_type.id, name=label, active=True))
        db.commit()
        print("Done. Changes are saved.")


if __name__ == "__main__":
    main()
