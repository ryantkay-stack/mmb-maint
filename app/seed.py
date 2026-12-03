"""Demo and pilot setup data.

Loads the default lookup lists and builds the hierarchy:

    Property → Building → Floor → Unit → Room

Equipment is placed where it lives:
- Property level: backup generator, fire pump, fire suppression, fire alarm, main electrical, loading door
- Building level: elevator
- Floor level: hallway HVAC and trash chute on each floor
- Unit level: split system, refrigerator, range, managed door lock
- Room level: the Floor 1 rooms from layout.py

Floor count, equipment, and the building name are placeholders. The unit and room layout comes from layout.py.
Running this twice does not duplicate records.
"""
import datetime as dt

from sqlalchemy import func, insert, select

from . import defaults, layout, services
from .models import (
    Asset, Building, ChecklistTemplate, ChecklistTemplateItem, Floor, LookupValue,
    Location, PMSchedule, Property, Unit, User, Workgroup, condition_modes, mode_actions,
    user_properties, user_workgroups,
)

PILOT_FLOORS = 12         # residential floors above the basement
BASEMENT_LEVEL = -1       # basement sits below floor 1 and holds no units or rooms

PROPERTY_ASSETS = [
    ("Backup generator (confirm make and size)", "Backup generator"),
    ("Diesel fire pump", "Diesel fire pump"),
    ("Fire suppression system", "Fire suppression system"),
    ("Fire alarm panel", "Fire alarm panel"),
    ("Main electrical panel", "Electrical panel"),
    ("Roll-up door (loading)", "Roll-up door"),
]

BUILDING_ASSETS = [
    ("Elevator 1", "Elevator"),
]

FLOOR_ASSETS = [
    ("Hallway HVAC unit (confirm location)", "Hallway HVAC unit"),
    ("Trash chute", "Trash chute"),
]

UNIT_ASSETS = [
    ("Split system", "Split system (unit)"),
    ("Refrigerator", "Refrigerator"),
    ("Range", "Range or oven"),
    ("Door lock", "Door lock (managed)"),
]


def _lookup_map(db, list_name):
    rows = db.scalars(select(LookupValue).where(LookupValue.list_name == list_name)).all()
    return {r.value: r for r in rows}


def _ensure_lookups(db):
    for list_name, values in defaults.ALL_LISTS.items():
        existing = _lookup_map(db, list_name)
        for order, value in enumerate(values, start=1):
            if value not in existing:
                db.add(LookupValue(list_name=list_name, value=value, sort_order=order))
    db.flush()


def _ensure_links(db):
    conditions = _lookup_map(db, "failure_condition")
    modes = _lookup_map(db, "failure_mode")
    actions = _lookup_map(db, "failure_action")

    existing = {(r.condition_id, r.mode_id) for r in db.execute(select(
        condition_modes.c.condition_id, condition_modes.c.mode_id))}
    for cond, mode_list in defaults.CONDITION_MODES.items():
        for mode in mode_list:
            key = (conditions[cond].id, modes[mode].id)
            if key not in existing:
                db.execute(insert(condition_modes).values(condition_id=key[0], mode_id=key[1]))

    existing = {(r.mode_id, r.action_id) for r in db.execute(select(
        mode_actions.c.mode_id, mode_actions.c.action_id))}
    for mode, action_list in defaults.MODE_ACTIONS.items():
        for action in action_list:
            key = (modes[mode].id, actions[action].id)
            if key not in existing:
                db.execute(insert(mode_actions).values(mode_id=key[0], action_id=key[1]))
    db.flush()


def _add_asset(db, types, name, type_value, **scope):
    """Create an asset with its scope derived from the most specific level given."""
    resolved = services.resolve_scope(db, **scope)
    db.add(Asset(name=name, asset_type_id=types[type_value].id, active=True, **resolved))


def seed_demo(db, today: dt.date | None = None):
    today = today or dt.date.today()
    _ensure_lookups(db)
    _ensure_links(db)

    if db.scalar(select(func.count(Property.id))) > 0:
        db.commit()
        return "Already seeded; lookups refreshed."

    types = _lookup_map(db, "asset_type")
    trades = _lookup_map(db, "trade")
    location_types = _lookup_map(db, "location_type")

    prop = Property(name="The Ranstead", code="RANS", address="1813 Ranstead St, Philadelphia, PA 19103")
    db.add(prop)
    db.flush()

    building = Building(property_id=prop.id, name="Main building")
    db.add(building)
    db.flush()

    floors = {}
    basement = Floor(property_id=prop.id, building_id=building.id, name="Basement", level=BASEMENT_LEVEL)
    db.add(basement)
    floors[BASEMENT_LEVEL] = basement
    for level in range(1, PILOT_FLOORS + 1):
        floor = Floor(property_id=prop.id, building_id=building.id, name=f"Floor {level}", level=level)
        db.add(floor)
        floors[level] = floor
    db.flush()

    units = []
    for i, (level, number) in enumerate(layout.unit_slots(), start=1):
        occupancy = "Vacant" if i % 10 == 0 else "Leased"
        unit = Unit(property_id=prop.id, building_id=building.id, floor_id=floors[level].id,
                    unit_number=number, occupancy_status=occupancy)
        db.add(unit)
        units.append(unit)
    db.flush()

    # Floor 1 rooms (the Ranstead layout in layout.py)
    for name, type_value in layout.FLOOR_1_ROOMS:
        db.add(Location(property_id=prop.id, floor_id=floors[1].id, unit_id=None,
                        name=name, location_type=type_value if type_value in location_types else "Room"))
    db.flush()

    # Equipment at each level
    for name, type_value in PROPERTY_ASSETS:
        _add_asset(db, types, name, type_value, property_id=prop.id)
    for name, type_value in BUILDING_ASSETS:
        _add_asset(db, types, name, type_value, building_id=building.id)
    for level, floor in floors.items():
        if level == BASEMENT_LEVEL:
            continue  # hallway HVAC and trash chute are on the residential floors
        for name, type_value in FLOOR_ASSETS:
            _add_asset(db, types, f"{name} ({floor.name})", type_value, floor_id=floor.id)

    hvac_assets = {}
    for unit in units:
        for label, type_value in UNIT_ASSETS:
            _add_asset(db, types, f"{label} (Unit {unit.unit_number})", type_value, unit_id=unit.id)
            if type_value == "Split system (unit)":
                hvac_assets[unit.id] = db.scalars(select(Asset).where(
                    Asset.unit_id == unit.id, Asset.asset_type_id == types[type_value].id)).one()
    db.flush()

    maintenance = Workgroup(name="Maintenance", property_id=prop.id)
    hvac_group = Workgroup(name="HVAC", property_id=prop.id)
    db.add_all([maintenance, hvac_group])
    db.flush()

    users = {
        "admin": User(display_name="Site Administrator", role="Administrator"),
        "manager": User(display_name="Property manager (placeholder)", role="Manager"),
        "hvac": User(display_name="HVAC technician (placeholder)", role="Technician"),
        "maint": User(display_name="Maintenance technician (placeholder)", role="Technician"),
        "viewer": User(display_name="Viewer (placeholder)", role="Viewer"),
    }
    db.add_all(users.values())
    db.flush()

    for key in ("manager", "hvac", "maint", "viewer"):
        db.execute(insert(user_properties).values(user_id=users[key].id, property_id=prop.id))
    db.execute(insert(user_workgroups).values(user_id=users["hvac"].id, workgroup_id=hvac_group.id))
    db.execute(insert(user_workgroups).values(user_id=users["maint"].id, workgroup_id=maintenance.id))

    template = ChecklistTemplate(property_id=prop.id, name="Weekly walkthrough (draft)")
    template.items = [ChecklistTemplateItem(sort_order=i, description=text)
                      for i, text in enumerate(defaults.WEEKLY_WALKTHROUGH, start=1)]
    db.add(template)
    db.flush()

    next_monday = today + dt.timedelta(days=(7 - today.weekday()) % 7 or 7)
    db.add(PMSchedule(
        property_id=prop.id, name="Weekly walkthrough", building_id=building.id,
        priority="Normal", interval_unit="weeks", interval_count=1,
        next_due_date=next_monday, default_workgroup_id=maintenance.id,
        checklist_template_id=template.id,
        description="Weekly building walkthrough using the checklist.",
    ))

    # Filters are staggered across 90 days so the first run doesn't create 84 work orders at once.
    for i, unit in enumerate(units):
        asset = hvac_assets[unit.id]
        db.add(PMSchedule(
            property_id=prop.id, name="Replace HVAC filter", description="Replace the unit's HVAC filter.",
            building_id=unit.building_id, floor_id=unit.floor_id, unit_id=unit.id, asset_id=asset.id,
            priority="Normal", interval_unit="months", interval_count=3,
            next_due_date=today + dt.timedelta(days=(i * 7) % 90),
            default_trade_id=trades["HVAC"].id, default_workgroup_id=hvac_group.id,
        ))

    db.commit()
    return (f"Loaded {len(units)} units on {PILOT_FLOORS} floors plus the basement, "
            "equipment, users, and schedules.")
