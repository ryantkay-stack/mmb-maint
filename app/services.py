"""Business rules for Maj Management CMMS.

Everything that decides who can see or change a record, how work orders are
completed, how PM work is generated, and where things sit in the location
hierarchy (Property → Floor → Unit → Room) lives here.
"""
import calendar
import re
import datetime as dt

from sqlalchemy import and_, false, func, or_, select, update
from sqlalchemy import event
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import get_history

from . import layout
from .models import (
    ASSIGNEE_TYPES, ArchivedRecord, Asset, Base, Building, ChangeHistory, CHECKLIST_RESULTS, ChecklistTemplate, COST_KINDS,
    Document, Floor, INTERVAL_UNITS, Location, LookupValue, OCCUPANCY_STATUSES,
    OPEN_STATUSES, PMSchedule, PRIORITIES, Property, TimeEntry, Unit, User, WorkOrderCost,
    Vendor, WORK_ORDER_STATUSES, WorkOrder, WorkOrderAssignment,
    WorkOrderChecklistItem, Workgroup, history_payload, utcnow,
    user_workgroups,
)

# ---------------------------------------------------------------------------
# Audit trail
# ---------------------------------------------------------------------------

from .models import ServiceRequest  # noqa: E402
from .models import CHARGE_STATUSES, WorkOrderPart  # noqa: E402
from .models import NumberSequence, user_properties  # noqa: E402
from sqlalchemy import func as sa_func
from .scheduler import local_now, local_today  # noqa: E402

from .models import Code, InventoryItem, InventoryStock  # noqa: E402 (barcodes, codes and spare parts)

_AUDITED = (
    ServiceRequest, WorkOrder, WorkOrderAssignment, TimeEntry, WorkOrderChecklistItem, Unit,
    Asset, PMSchedule, Vendor, User, Workgroup, LookupValue, Building, Floor,
    Location, Document, Property, WorkOrderCost, InventoryItem,
)


def _column_values(obj) -> dict:
    return {c.key: getattr(obj, c.key) for c in obj.__table__.columns}


@event.listens_for(Session, "before_flush")
def _audit_before_flush(session, flush_context, instances):
    pending = session.info.setdefault("_audit_pending", [])
    for obj in session.new:
        if isinstance(obj, _AUDITED):
            pending.append(("create", obj, None))
    for obj in session.deleted:
        if isinstance(obj, _AUDITED):
            pending.append(("delete", obj, None))
    for obj in session.dirty:
        if not isinstance(obj, _AUDITED) or not session.is_modified(obj):
            continue
        changed = {}
        for col in obj.__table__.columns:
            hist = get_history(obj, col.key)
            if hist.has_changes():
                old = hist.deleted[0] if hist.deleted else None
                new = hist.added[0] if hist.added else None
                changed[col.key] = [old, new]
        if changed:
            pending.append(("update", obj, changed))


@event.listens_for(Session, "before_flush")
def _unit_sort_key_before_flush(session, flush_context, instances):
    """Keeps units' numeric sort key in step with their number, so 209 sorts before 1001."""
    from .models import unit_sort_key
    for obj in list(session.new) + list(session.dirty):
        if isinstance(obj, Unit) and obj.unit_number is not None:
            obj.sort_key = unit_sort_key(obj.unit_number)


def backfill_unit_sort_keys(session: Session) -> int:
    """Fills the sort key on units saved before it existed. Returns how many were filled."""
    from .models import unit_sort_key
    rows = list(session.scalars(select(Unit).where(Unit.sort_key.is_(None))))
    for unit in rows:
        unit.sort_key = unit_sort_key(unit.unit_number)
    session.commit()
    return len(rows)


def _document_property(session: Session, doc) -> str | None:
    if doc.parent_type == "property":
        return doc.parent_id
    model = {"building": Building, "floor": Floor, "unit": Unit, "location": Location, "asset": Asset,
             "pm_schedule": PMSchedule, "work_order": WorkOrder}.get(doc.parent_type)
    parent = session.get(model, doc.parent_id) if model else None
    return getattr(parent, "property_id", None)


@event.listens_for(Session, "before_flush")
def _fill_property_links(session, flush_context, instances):
    """Child records and documents take their property from their parent, so reports and access
    checks don't need a chain of joins. Set once, when the record is first saved."""
    from .models import Document
    with session.no_autoflush:
        for obj in list(session.new):
            if not hasattr(obj, "property_id") or getattr(obj, "property_id", None):
                continue
            if isinstance(obj, Document):
                obj.property_id = _document_property(session, obj)
            elif getattr(obj, "work_order_id", None):
                wo = session.get(WorkOrder, obj.work_order_id)
                obj.property_id = wo.property_id if wo else None


@event.listens_for(Session, "after_flush")
def _audit_after_flush(session, flush_context):
    pending = session.info.pop("_audit_pending", [])
    reason = session.info.get("change_reason")
    actor_id = session.info.get("actor_id")
    for action, obj, changed in pending:
        fields = changed if action == "update" else _column_values(obj)
        history_property = getattr(obj, "property_id", None) or (
            str(obj.id) if obj.__tablename__ == "properties" else None)
        session.add(ChangeHistory(
            property_id=history_property,
            table_name=obj.__tablename__,
            record_id=str(obj.id),
            action=action,
            changed_fields=history_payload(fields),
            reason=reason,
            changed_by_id=actor_id,
            changed_at=utcnow(),
            record_label=record_label(obj),
        ))


# ---------------------------------------------------------------------------
# Lookups
# ---------------------------------------------------------------------------

def lookup_options(session: Session, list_name: str, include_inactive: bool = False):
    q = select(LookupValue).where(LookupValue.list_name == list_name)
    if not include_inactive:
        q = q.where(LookupValue.active.is_(True))
    return list(session.scalars(q.order_by(LookupValue.sort_order, LookupValue.value)))


def get_lookup(session: Session, list_name: str, value: str) -> LookupValue | None:
    return session.scalar(select(LookupValue).where(
        LookupValue.list_name == list_name, LookupValue.value == value))


# ---------------------------------------------------------------------------
# Users, access, and visibility
# ---------------------------------------------------------------------------

def user_property_ids(user: User) -> list[str]:
    return [p.id for p in user.properties]


def user_workgroup_ids(user: User) -> list[str]:
    return [w.id for w in user.workgroups]


MIN_PASSWORD_LENGTH = 8


def set_sign_in(user: User, login_name: str, password: str | None) -> None:
    """Sets the sign-in name and password for a person. Passwords are stored as hashes only."""
    from werkzeug.security import generate_password_hash
    login_name = (login_name or "").strip().lower()
    if not login_name or " " in login_name:
        raise ValueError("Enter a sign-in name with no spaces, such as siteadmin.")
    if password is None and not user.password_hash:
        raise ValueError("Set a password for this person as well.")
    if password is not None:
        if len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"Use a password of at least {MIN_PASSWORD_LENGTH} characters.")
        user.password_hash = generate_password_hash(password)
    user.login_name = login_name


def authenticate(session: Session, login_name: str, password: str) -> User | None:
    from werkzeug.security import check_password_hash
    user = session.scalars(select(User).where(
        User.login_name == (login_name or "").strip().lower(), User.active.is_(True))).first()
    if user and user.password_hash and check_password_hash(user.password_hash, password or ""):
        return user
    return None


def property_code_for(session: Session, requested: str | None, name: str, exclude_id: str | None = None) -> str:
    """A property's short code: the requested one if it is valid and free, otherwise one made from the name."""
    from .migrations import make_code
    code = re.sub(r"[^A-Za-z0-9]", "", requested or "").upper()
    if requested and not (2 <= len(code) <= 8):
        raise ValueError("A property code is 2 to 8 letters or numbers, such as RANS.")
    if not code:
        taken = {c for c, pid in session.execute(select(Property.code, Property.id).where(
            Property.code.is_not(None))) if pid != exclude_id}
        return make_code(name, taken)
    clash = session.scalar(select(Property.id).where(Property.code == code,
                                                     Property.id != (exclude_id or "")))
    if clash:
        raise ValueError(f"The code {code} is already used by another property.")
    return code


def can_see_cost_fields(user: User | None) -> bool:
    """Costs are for administrators and managers, as on the Costs page."""
    return user is not None and user.role in ("Administrator", "Manager")


def visible_property_ids(user: User) -> list[str] | None:
    """None means every property (administrators)."""
    if user.role == "Administrator":
        return None
    return user_property_ids(user)


def _current_assignment_work_order_ids(user: User):
    """Work order IDs currently assigned to this user or one of their workgroups."""
    wg_ids = user_workgroup_ids(user)
    conditions = [WorkOrderAssignment.user_id == user.id]
    if wg_ids:
        conditions.append(WorkOrderAssignment.workgroup_id.in_(wg_ids))
    return select(WorkOrderAssignment.work_order_id).where(
        WorkOrderAssignment.unassigned_at.is_(None), or_(*conditions))


def visible_work_orders(user: User, property_id: str | None = None):
    """The single visibility rule for work orders.

    Administrator: everything.
    Manager, Viewer: work orders in their assigned properties.
    Technician: as above, but only work assigned to them or their workgroups,
    plus unassigned work, which they can see but not change.
    """
    q = select(WorkOrder)
    prop_ids = visible_property_ids(user)
    if prop_ids is not None:
        if not prop_ids:
            return q.where(false())
        q = q.where(WorkOrder.property_id.in_(prop_ids))
    if user.role == "Technician":
        any_current = select(WorkOrderAssignment.work_order_id).where(
            WorkOrderAssignment.unassigned_at.is_(None))
        q = q.where(or_(
            WorkOrder.id.in_(_current_assignment_work_order_ids(user)),
            WorkOrder.id.not_in(any_current),
        ))
    if property_id:
        q = q.where(WorkOrder.property_id == property_id)
    return q


def is_assigned_to(session: Session, user: User, work_order: WorkOrder) -> bool:
    ids = session.scalars(_current_assignment_work_order_ids(user)).all()
    return work_order.id in ids


def effective_role(session: Session, user: User, property_id: str | None) -> str | None:
    """The role a person has at one property, or None when they have no access there.
    An administrator is an administrator everywhere. Otherwise the role set for that property
    applies, and if none is set, the person's own role."""
    if user.role == "Administrator":
        return "Administrator"
    if property_id is None:
        return None
    row = session.execute(select(user_properties.c.role).where(
        user_properties.c.user_id == user.id, user_properties.c.property_id == property_id)).first()
    if row is None:
        return None
    return row[0] or user.role


def can_manage_property(session: Session, user: User, property_id: str | None) -> bool:
    return effective_role(session, user, property_id) in ("Administrator", "Manager")


def can_edit_work_order(session: Session, user: User, work_order: WorkOrder) -> bool:
    role = effective_role(session, user, work_order.property_id)
    if role in ("Administrator", "Manager"):
        return True
    if role == "Technician":
        return is_assigned_to(session, user, work_order)
    return False  # Viewer or no access


def can_view_work_order(session: Session, user: User, work_order: WorkOrder) -> bool:
    return session.scalar(visible_work_orders(user).where(WorkOrder.id == work_order.id)) is not None


def can_see_property(user: User, property_id: str | None) -> bool:
    if property_id is None:
        return False
    return user.role == "Administrator" or property_id in user_property_ids(user)


# ---------------------------------------------------------------------------
# Location hierarchy: Property → Floor → Unit → Room
# ---------------------------------------------------------------------------

SCOPE_KEYS = ("property_id", "building_id", "floor_id", "unit_id", "location_id")


def resolve_scope(session: Session, property_id=None, building_id=None, floor_id=None,
                  unit_id=None, location_id=None) -> dict:
    """Fill in the full location from the most specific level given.

    Property → Building → Floor → Unit → Room. Giving a room fills in its unit,
    floor, building and property. Giving a floor fills in its building and
    property. The returned dict always has every key, so any record can be
    filtered by any level.
    """
    scope = {key: None for key in SCOPE_KEYS}
    if location_id:
        loc = session.get(Location, location_id)
        if loc is None:
            raise ValueError("That room no longer exists.")
        scope["location_id"] = loc.id
        scope["unit_id"] = loc.unit_id
        scope["floor_id"] = loc.floor_id
    elif unit_id:
        unit = session.get(Unit, unit_id)
        if unit is None:
            raise ValueError("That unit no longer exists.")
        scope["unit_id"] = unit.id
        scope["floor_id"] = unit.floor_id
    elif floor_id:
        floor = session.get(Floor, floor_id)
        if floor is None:
            raise ValueError("That floor no longer exists.")
        scope["floor_id"] = floor.id
    elif building_id:
        building = session.get(Building, building_id)
        if building is None:
            raise ValueError("That building no longer exists.")
        scope["building_id"] = building.id
    elif property_id:
        prop = session.get(Property, property_id)
        if prop is None:
            raise ValueError("That property no longer exists.")
        scope["property_id"] = prop.id
    else:
        raise ValueError("Choose where this applies: property, building, floor, unit, or room.")

    # Derive the broader levels from the most specific one.
    if scope["floor_id"]:
        floor = session.get(Floor, scope["floor_id"])
        scope["building_id"] = floor.building_id
    if scope["building_id"]:
        building = session.get(Building, scope["building_id"])
        scope["property_id"] = building.property_id
    elif scope["property_id"] is None:
        # Unit or room under a floor: the property comes from the floor's building.
        if scope["floor_id"]:
            scope["property_id"] = session.get(Floor, scope["floor_id"]).property_id
    return scope


def scope_from_choice(session: Session, value: str) -> dict:
    """Turn a dropdown value such as 'unit:<id>' into a full location."""
    if not value or ":" not in value:
        raise ValueError("Choose where this applies.")
    level, target = value.split(":", 1)
    keys = {"property": "property_id", "building": "building_id", "floor": "floor_id",
            "unit": "unit_id", "location": "location_id"}
    if level not in keys:
        raise ValueError("Choose where this applies.")
    return resolve_scope(session, **{keys[level]: target})


def choice_for(record) -> str:
    """The dropdown value that matches a record's most specific location."""
    for level in ("location", "unit", "floor", "building"):
        if getattr(record, f"{level}_id", None):
            return f"{level}:{getattr(record, f'{level}_id')}"
    return f"property:{record.property_id}"


def scope_choices(session: Session, user: User) -> list[tuple[str, str]]:
    """Every place the user can attach something to, as (value, label) pairs,
    in hierarchy order."""
    options = []
    prop_ids = visible_property_ids(user)
    props_q = select(Property).where(Property.active.is_(True)).order_by(Property.name)
    if prop_ids is not None:
        props_q = props_q.where(Property.id.in_(prop_ids))
    for prop in session.scalars(props_q):
        options.append((f"property:{prop.id}", prop.name))
        for building in session.scalars(select(Building).where(
                Building.property_id == prop.id, Building.active.is_(True)).order_by(Building.name)):
            b_base = f"{prop.name} > {building.name}"
            options.append((f"building:{building.id}", b_base))
            floors = session.scalars(select(Floor).where(
                Floor.building_id == building.id, Floor.active.is_(True)).order_by(Floor.level, Floor.name))
            for floor in floors:
                f_base = f"{b_base} > {floor.name}"
                options.append((f"floor:{floor.id}", f_base))
                for loc in session.scalars(select(Location).where(
                        Location.floor_id == floor.id, Location.unit_id.is_(None),
                        Location.active.is_(True)).order_by(Location.name)):
                    options.append((f"location:{loc.id}", f"{f_base} > {loc.name}"))
                for unit in session.scalars(select(Unit).where(
                        Unit.floor_id == floor.id, Unit.active.is_(True)).order_by(Unit.sort_key, Unit.unit_number)):
                    u_base = f"{f_base} > Unit {unit.unit_number}"
                    options.append((f"unit:{unit.id}", u_base))
                    for loc in session.scalars(select(Location).where(
                            Location.unit_id == unit.id, Location.active.is_(True)).order_by(Location.name)):
                        options.append((f"location:{loc.id}", f"{u_base} > {loc.name}"))
    return options


def location_path(session: Session, record) -> list[tuple[str, str, str]]:
    """Breadcrumb for a record: [(label, kind, id), ...] from the property down to the
    most specific level. A location record (property, building, floor, unit, or room)
    includes itself as the last crumb."""
    path = []
    prop_id = getattr(record, "property_id", None) or (
        record.id if isinstance(record, Property) else None)
    prop = session.get(Property, prop_id) if prop_id else None
    if prop:
        path.append((prop.name, "property", prop.id))
    levels = [
        ("building", Building, lambda obj: obj.name),
        ("floor", Floor, lambda obj: obj.name),
        ("unit", Unit, lambda obj: f"Unit {obj.unit_number}"),
        ("location", Location, lambda obj: obj.name),
    ]
    for kind, model, label_of in levels:
        if isinstance(record, model):
            target_id = record.id
        else:
            target_id = getattr(record, f"{kind}_id", None)
        if not target_id:
            continue
        obj = session.get(model, target_id)
        if obj is not None:
            path.append((label_of(obj), kind, obj.id))
    return path


# ---------------------------------------------------------------------------
# Work orders
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Deleting, deactivating, and moving places
# ---------------------------------------------------------------------------

_TABLE_NAMES = {
    "units": "units", "locations": "rooms", "assets": "assets", "buildings": "buildings",
    "floors": "floors", "work_orders": "work orders", "pm_schedules": "PM schedules",
    "time_entries": "time entries", "work_order_costs": "costs", "requests": "requests",
    "vendors": "vendors", "users": "users", "work_order_assignments": "assignments",
    "work_order_checklist_items": "checklist items", "user_workgroups": "workgroup memberships",
    "user_properties": "property access", "vendor_trades": "trades", "lookup_values": "list items",
    "workgroups": "workgroups", "properties": "properties",
}

_LEVEL_ORDER = ("property", "building", "floor", "unit", "location")


def record_label(record) -> str:
    """A short name for a record, for messages."""
    if isinstance(record, Unit):
        return f"Unit {record.unit_number}"
    for attr in ("name", "display_name", "number", "address"):
        value = getattr(record, attr, None)
        if value:
            return str(value)
    return str(record.id)


def references_to(session: Session, record) -> dict[str, int]:
    """How many rows in other tables point at this record, keyed by table name.
    Empty means nothing depends on it, so it can be deleted outright."""
    found = {}
    target_name = record.__table__.name
    for table in Base.metadata.sorted_tables:
        for fk in table.foreign_keys:
            if fk.column.table.name != target_name:
                continue
            count = session.scalar(select(func.count()).select_from(table)
                                   .where(fk.parent == record.id)) or 0
            if count:
                found[table.name] = found.get(table.name, 0) + count
    return found


def remove_record(session: Session, record, parent_type: str | None = None) -> tuple[str, str, list[str]]:
    """Deletes a record when nothing refers to it, moving it to the archive first. Otherwise
    hides it by deactivating it, so the history and the records that point at it stay intact.

    The archive keeps every field and the attached file list. Field-level history is in the
    audit log. Attached files stay on disk, so the archive can still open them.

    Returns (outcome, message, []). Outcome is "deleted", "deactivated", or "refused"
    (refused when the record has no active flag to hide it with).
    """
    label = record_label(record)
    found = references_to(session, record)
    if found:
        detail = ", ".join(f"{n} {_TABLE_NAMES.get(t, t)}" for t, n in
                           sorted(found.items(), key=lambda kv: -kv[1]))
        if hasattr(record, "active"):
            record.active = False
            return ("deactivated",
                    f"{label} is used by {detail}, so it was deactivated instead. It is hidden "
                    "from lists, and its history is kept.", [])
        return ("refused", f"{label} is used by {detail}, so it can't be deleted.", [])

    docs = []
    if parent_type:
        docs = list(session.scalars(select(Document).where(
            Document.parent_type == parent_type, Document.parent_id == record.id)))
    session.add(ArchivedRecord(
        property_id=(str(record.id) if record.__tablename__ == "properties" else getattr(record, "property_id", None)),
        table_name=record.__tablename__, record_id=str(record.id), label=label,
        snapshot=history_payload({"fields": _column_values(record),
                                  "documents": [_column_values(d) for d in docs]}),
        archived_by_id=session.info.get("actor_id"), archived_at=utcnow()))
    for doc in docs:
        session.delete(doc)
    session.execute(_sa_delete(Code).where(Code.entity_id == str(record.id)))
    session.delete(record)
    return ("deleted", f"{label} was archived. Its history is in the audit log.", [])


def propagate_scope(session: Session, level: str, record_id: str, scope: dict) -> None:
    """After a unit or room moves, the records inside it take its new parent levels.
    `scope` holds the new parent ids (property_id, building_id, floor_id, and unit_id
    when moving a room)."""
    key = f"{level}_id"
    above = [f"{lvl}_id" for lvl in _LEVEL_ORDER[:_LEVEL_ORDER.index(level)]]
    for table in Base.metadata.sorted_tables:
        if key not in table.c:
            continue
        values = {col: scope.get(col) for col in above if col in table.c}
        if values:
            session.execute(update(table).where(table.c[key] == record_id).values(**values))


def move_unit(session: Session, unit, floor) -> None:
    unit.property_id = floor.property_id
    unit.building_id = floor.building_id
    unit.floor_id = floor.id
    session.flush()
    propagate_scope(session, "unit", unit.id, {
        "property_id": floor.property_id, "building_id": floor.building_id, "floor_id": floor.id})


def move_room(session: Session, room, scope: dict) -> None:
    """`scope` comes from resolve_scope: the room's new floor, and unit if it sits in one."""
    room.property_id = scope["property_id"]
    room.floor_id = scope["floor_id"]
    room.unit_id = scope["unit_id"]
    session.flush()
    propagate_scope(session, "location", room.id, scope)


def apply_building_layout(session: Session, building) -> str:
    """Rebuilds the Ranstead floors, units, and Floor 1 rooms from layout.py.

    Units keep their history, equipment, and occupancy: they are renumbered and moved
    to match the new layout in order, and equipment names that mention the old unit
    number are updated. Rooms not on the new Floor 1 list are deleted, or deactivated
    when something still refers to them. Raises ValueError before changing anything
    when the building doesn't have the floors or unit count the layout needs.
    """
    if building.name != layout.BUILDING_NAME:
        raise ValueError(f"This layout is for the {layout.BUILDING_NAME} only. Nothing was changed.")
    prop = session.get(Property, building.property_id)
    prop.name = layout.PROPERTY_NAME
    if not (prop.address or "").strip():
        prop.address = layout.PROPERTY_ADDRESS
    floors = {f.level: f for f in session.scalars(select(Floor).where(Floor.building_id == building.id))}
    slots = layout.unit_slots()
    missing = sorted(({lvl for lvl, _ in slots} | {1}) - set(floors))
    if missing:
        raise ValueError(f"The building is missing floor levels {missing}. Nothing was changed.")
    units = list(session.scalars(select(Unit).where(Unit.building_id == building.id)))
    if len(units) != len(slots):
        raise ValueError(f"This building has {len(units)} units, but the layout has {len(slots)}. "
                         "Nothing was changed.")

    # Rooms: keep the Floor 1 rooms on the new list, remove the rest.
    floor1 = floors[1]
    wanted = {name for name, _ in layout.FLOOR_1_ROOMS}
    floor_ids = {f.id for f in floors.values()}
    keep: set[str] = set()
    removed = {"deleted": 0, "deactivated": 0}
    for room in list(session.scalars(select(Location).where(Location.property_id == building.property_id))):
        if room.floor_id not in floor_ids or not room.active:
            continue
        if room.floor_id == floor1.id and room.unit_id is None and room.name in wanted and room.name not in keep:
            keep.add(room.name)
            continue
        outcome, _message, _files = remove_record(session, room)
        removed[outcome] = removed.get(outcome, 0) + 1
    added = 0
    for name, room_type in layout.FLOOR_1_ROOMS:
        if name not in keep:
            session.add(Location(property_id=building.property_id, floor_id=floor1.id, unit_id=None,
                                 name=name, location_type=room_type, active=True))
            added += 1
    session.flush()

    # Units: renumber in order. Two steps so no unit number is ever used twice at once.
    floor_by_id = {f.id: f for f in floors.values()}
    old_order = sorted(units, key=lambda u: (
        floor_by_id[u.floor_id].level if u.floor_id in floor_by_id else 0, u.unit_number))
    old_numbers = {u.id: u.unit_number for u in old_order}
    for i, unit in enumerate(old_order):
        unit.unit_number = f"tmp{i:03d}"
    session.flush()
    renamed_assets = 0
    units_changed = 0
    for unit, (level, number) in zip(old_order, slots):
        old = old_numbers[unit.id]
        if old != number or unit.floor_id != floors[level].id:
            units_changed += 1
        unit.unit_number = number
        move_unit(session, unit, floors[level])
        if old != number:
            for asset in session.scalars(select(Asset).where(Asset.unit_id == unit.id)):
                new_name = asset.name.replace(f"(Unit {old})", f"(Unit {number})")
                if new_name != asset.name:
                    asset.name = new_name
                    renamed_assets += 1
    session.flush()

    return (f"Layout applied: {units_changed} of {len(slots)} units moved or renumbered "
            f"({renamed_assets} equipment names updated). "
            f"Floor 1 rooms: {added} added, {len(keep)} kept, {removed['deleted']} deleted, "
            f"{removed['deactivated']} deactivated because they are in use.")


def next_number(session: Session, property_id: str, kind: str, prefix: str) -> str:
    """Next record number for one property, e.g. RANS-WO-000001. Each property counts on its own."""
    seq = session.get(NumberSequence, (property_id, kind), with_for_update=True)
    if seq is None:
        seq = NumberSequence(property_id=property_id, kind=kind, value=0)
        session.add(seq)
        session.flush()
    seq.value += 1
    prop = session.get(Property, property_id)
    code = (prop.code if prop and prop.code else "PROP")
    return f"{code}-{prefix}-{seq.value:06d}"


def next_work_order_number(session: Session, property_id: str) -> str:
    return next_number(session, property_id, "WO", "WO")


def _assign(session: Session, work_order: WorkOrder, assignee_type: str, target_id: str, actor: User | None):
    if assignee_type not in ASSIGNEE_TYPES:
        raise ValueError(f"Unknown assignee type: {assignee_type}")
    kwargs = {"user_id": None, "workgroup_id": None, "trade_id": None, "vendor_id": None}
    kwargs[{"user": "user_id", "workgroup": "workgroup_id",
            "trade": "trade_id", "vendor": "vendor_id"}[assignee_type]] = target_id
    row = WorkOrderAssignment(
        work_order_id=work_order.id, assignee_type=assignee_type,
        assigned_by_id=actor.id if actor else None, **kwargs)
    session.add(row)
    return row


def reassign(session: Session, work_order: WorkOrder, assignee_type: str, target_id: str, actor: User):
    """Closes current assignments and adds the new one. Old rows remain for history."""
    for a in work_order.assignments:
        if a.unassigned_at is None:
            a.unassigned_at = utcnow()
    return _assign(session, work_order, assignee_type, target_id, actor)


def asset_ids_from(data) -> list[str]:
    """Asset ids from a form or record: a list under "asset_ids", or one id under "asset_id"."""
    if hasattr(data, "getlist"):  # a request form: repeated fields come as a list
        ids = data.getlist("asset_ids") or ([data.get("asset_id")] if data.get("asset_id") else [])
    else:
        ids = data.get("asset_ids")
        if ids is None:
            ids = [data["asset_id"]] if data.get("asset_id") else []
    if isinstance(ids, str):
        ids = [ids]
    return [i for i in dict.fromkeys(ids) if i]


def load_assets(session: Session, ids: list[str], property_id: str | None) -> list:
    """The chosen assets, sorted by name. Every one must exist and, when property_id is given,
    belong to that property. Raises ValueError with a plain reason."""
    if not ids:
        return []
    assets = list(session.scalars(select(Asset).where(Asset.id.in_(ids))))
    if len(assets) != len(ids):
        raise ValueError("One of the chosen assets could not be found.")
    if property_id is not None and any(a.property_id != property_id for a in assets):
        raise ValueError("Choose assets that belong to the same property as the record.")
    return sorted(assets, key=lambda a: a.name.lower())


def create_work_order(session: Session, data: dict, actor: User | None,
                      source_pm: PMSchedule | None = None) -> WorkOrder:
    """Creates a work order. The location can be given as a dropdown value
    ('where'), as explicit IDs, or taken from an asset."""
    title = (data.get("title") or "").strip()
    if not title:
        raise ValueError("A title is required.")
    if data.get("priority") not in PRIORITIES:
        raise ValueError("Choose a valid priority.")
    if not data.get("classification_id"):
        raise ValueError("Choose a classification.")

    assets = load_assets(session, asset_ids_from(data), None)
    asset = assets[0] if assets else None
    if data.get("where"):
        scope = scope_from_choice(session, data["where"])
    elif any(data.get(k) for k in ("location_id", "unit_id", "floor_id", "building_id", "property_id")):
        scope = resolve_scope(session, property_id=data.get("property_id"),
                              building_id=data.get("building_id"), floor_id=data.get("floor_id"),
                              unit_id=data.get("unit_id"), location_id=data.get("location_id"))
    elif asset is not None:
        scope = resolve_scope(session, property_id=asset.property_id, building_id=asset.building_id,
                              floor_id=asset.floor_id, unit_id=asset.unit_id, location_id=asset.location_id)
    else:
        raise ValueError("Choose where this applies: property, building, floor, unit, or room.")

    if actor is not None and not can_see_property(actor, scope["property_id"]):
        raise ValueError("You don't have access to that property.")
    assets = load_assets(session, asset_ids_from(data), scope["property_id"])
    asset = assets[0] if assets else None

    unit = session.get(Unit, scope["unit_id"]) if scope["unit_id"] else None
    occupancy = unit.occupancy_status if unit else None
    tenant_notes = data.get("tenant_entry_notes") or None
    if occupancy != "Leased":
        tenant_notes = None  # Tenant access notes only apply to leased units.

    wo = WorkOrder(
        number=next_work_order_number(session, scope["property_id"]),
        property_id=scope["property_id"],
        building_id=scope["building_id"],
        floor_id=scope["floor_id"],
        unit_id=scope["unit_id"],
        location_id=scope["location_id"],
        asset_id=asset.id if asset else None,
        assets=assets,
        classification_id=data["classification_id"],
        priority=data["priority"],
        status="Open",
        title=title,
        description=data.get("description") or None,
        requested_by=data.get("requested_by") or None,
        request_source_id=data.get("request_source_id") or None,
        condition_id=data.get("condition_id") or None,
        failure_mode_id=data.get("failure_mode_id") or None,
        action_id=data.get("action_id") or None,
        occupancy_at_creation=occupancy,
        due_date=data.get("due_date"),
        tenant_entry_notes=tenant_notes,
        safety_flags=data.get("safety_flags") or None,
        permit_required=bool(data.get("permit_required")),
        permit_number=data.get("permit_number") or None,
        source_pm_schedule_id=source_pm.id if source_pm else None,
        created_by_id=actor.id if actor else None,
        updated_by_id=actor.id if actor else None,
    )
    session.add(wo)
    session.flush()

    for target_type, target_id in data.get("assignments", []):
        _assign(session, wo, target_type, target_id, actor)

    if data.get("checklist_template_id"):
        template = session.get(ChecklistTemplate, data["checklist_template_id"])
        if template:
            for item in template.items:
                session.add(WorkOrderChecklistItem(
                    work_order_id=wo.id, sort_order=item.sort_order,
                    description=item.description))
    return wo


def add_checklist_to_work_order(session: Session, wo: WorkOrder, template_id: str | None) -> None:
    """Copies a checklist's items onto a work order that has no checklist yet. Raises ValueError."""
    if wo.status == "Completed":
        raise ValueError("This work order is completed. Reopen it to add a checklist.")
    if wo.checklist_items:
        raise ValueError("This work order already has a checklist. Add a checklist only to work orders without one.")
    template = session.get(ChecklistTemplate, template_id) if template_id else None
    if template is None or not template.active:
        raise ValueError("Choose a checklist.")
    if template.property_id != wo.property_id:
        raise ValueError("That checklist belongs to a different property.")
    for item in template.items:
        session.add(WorkOrderChecklistItem(work_order_id=wo.id, sort_order=item.sort_order,
                                           description=item.description))
    session.flush()


def edit_work_order(session: Session, wo: WorkOrder, changes: dict, actor: User, reason: str | None):
    """Edits a work order. Completed work orders need a stated reason, which is
    stored with every changed field in the history."""
    if wo.status == "Completed" and not (reason or "").strip():
        raise ValueError("This work order is completed. Enter a reason to change it.")
    for key, value in changes.items():
        setattr(wo, key, value)
    wo.updated_by_id = actor.id
    session.info["change_reason"] = (reason or "").strip() or None
    session.info["actor_id"] = actor.id
    session.flush()
    session.info.pop("change_reason", None)
    return wo


def set_status(session: Session, wo: WorkOrder, new_status: str, actor: User, reason: str | None = None):
    if new_status not in WORK_ORDER_STATUSES:
        raise ValueError("Unknown status.")
    if new_status == "Completed":
        # Completion has its own rules (notes, checklist, failure coding).
        raise ValueError("Use Mark completed to finish a work order.")
    if wo.status == "Completed" and new_status != "Completed":
        if not (reason or "").strip():
            raise ValueError("Enter a reason to reopen a completed work order.")
    if new_status == "In progress" and wo.started_at is None:
        wo.started_at = utcnow()
    wo.status = new_status
    wo.updated_by_id = actor.id
    session.info["change_reason"] = (reason or "").strip() or None
    session.info["actor_id"] = actor.id
    session.flush()
    session.info.pop("change_reason", None)


def complete_work_order(session: Session, wo: WorkOrder, notes: str, actor: User,
                        signed_off: bool = False):
    """Completion rules:
    - Completion notes are required.
    - Every checklist item must have a result.
    - Corrective work must be coded with a condition, failure mode, and action.
    """
    if wo.status in ("Completed", "Cancelled"):
        raise ValueError("This work order is already closed.")
    if not (notes or "").strip():
        raise ValueError("Describe the work done before completing.")
    if any(item.result is None for item in wo.checklist_items):
        raise ValueError("Tick every checklist item before completing the work order.")
    if wo.classification.value == "Corrective" and not (
            wo.condition_id and wo.failure_mode_id and wo.action_id):
        raise ValueError("Corrective work needs a condition, failure, and action before it can be completed.")

    wo.completion_notes = notes.strip()
    wo.status = "Completed"
    wo.completed_at = utcnow()
    wo.updated_by_id = actor.id
    if signed_off:
        wo.signed_off_by_id = actor.id
        wo.signed_off_at = utcnow()
    session.info["actor_id"] = actor.id
    session.flush()


def set_checklist_item_done(session: Session, item: WorkOrderChecklistItem, done: bool, actor: User) -> None:
    """Ticks or unticks one checklist item on a work order."""
    item.result = "Done" if done else None
    item.recorded_by_id = actor.id if done else None
    item.recorded_at = utcnow() if done else None
    session.info["actor_id"] = actor.id
    session.flush()


def record_checklist_result(session: Session, item: WorkOrderChecklistItem, result: str,
                            notes: str | None, actor: User):
    if result not in CHECKLIST_RESULTS:
        raise ValueError("Unknown checklist result.")
    item.result = result
    item.notes = (notes or "").strip() or None
    item.recorded_by_id = actor.id
    item.recorded_at = utcnow()
    session.info["actor_id"] = actor.id
    session.flush()


def hours_to_minutes(text: str | None) -> int:
    """Reads a decimal hours value such as 1, 1.5 or 0.25 (15 minutes)."""
    try:
        hours = float((text or "").strip())
    except ValueError:
        raise ValueError("Enter hours as a number, such as 1.5 or 0.25.")
    minutes = round(hours * 60)
    if minutes < 1 or minutes > 24 * 60:
        raise ValueError("Enter a time between 0.02 hours (1 minute) and 24 hours.")
    return minutes


def price_labor(entry: TimeEntry, user: User) -> None:
    """Copies the person's current hourly rate onto the entry and works out its cost.
    Later rate changes do not touch entries already logged."""
    entry.hourly_rate = user.hourly_rate
    entry.labor_cost = round(entry.minutes / 60 * user.hourly_rate, 2) if user.hourly_rate else 0.0


def add_time_entry(session: Session, wo: WorkOrder, user: User, work_date: dt.date,
                   minutes: int, notes: str | None) -> TimeEntry:
    if minutes <= 0 or minutes > 24 * 60:
        raise ValueError("Enter a time between 1 minute and 24 hours.")
    session.info["actor_id"] = user.id
    entry = TimeEntry(work_order_id=wo.id, user_id=user.id, work_date=work_date,
                      minutes=minutes, notes=(notes or "").strip() or None)
    price_labor(entry, user)
    session.add(entry)
    session.flush()
    return entry


def add_work_order_cost(session: Session, wo: WorkOrder, actor: User, kind: str, amount_text: str | None,
                        description: str | None, cost_date: dt.date, vendor_id: str | None = None,
                        invoice_number: str | None = None, notes: str | None = None,
                        charge_to: str | None = None, chargeable: bool = False) -> WorkOrderCost:
    """A vendor invoice or a miscellaneous cost on a work order."""
    if kind not in COST_KINDS:
        raise ValueError("Pick Vendor or Miscellaneous.")
    try:
        amount = round(float((amount_text or "").strip()), 2)
    except ValueError:
        raise ValueError("Enter the amount as a number, such as 125.00.")
    if amount <= 0 or amount > 10_000_000:
        raise ValueError("The amount must be more than zero.")
    description = (description or "").strip()
    if not description:
        raise ValueError("Describe what the cost is for.")
    if kind == "Vendor" and not vendor_id:
        raise ValueError("Choose the vendor who sent this cost.")
    charge_to = (charge_to or "").strip() or None
    if chargeable and not charge_to:
        raise ValueError("Say which tenant or lease this cost is charged to.")
    session.info["actor_id"] = actor.id
    cost = WorkOrderCost(
        work_order_id=wo.id, kind=kind, vendor_id=vendor_id if kind == "Vendor" else None,
        description=description, amount=amount, cost_date=cost_date,
        invoice_number=(invoice_number or "").strip() or None, notes=(notes or "").strip() or None,
        charge_to=charge_to if chargeable else None,
        charge_status="Not billed" if chargeable else None,
    )
    session.add(cost)
    session.flush()
    return cost


def set_charge_status(session: Session, cost: WorkOrderCost, actor: User, status: str) -> None:
    """Moves a tenant charge to Billed, Paid, Disputed, or back to Not billed. The audit log keeps the change."""
    if cost.charge_status is None:
        raise ValueError("This cost is not charged to a tenant or lease.")
    if status not in CHARGE_STATUSES:
        raise ValueError("Pick a charge status from the list.")
    session.info["actor_id"] = actor.id
    cost.charge_status = status


def add_work_order_part(session: Session, wo: WorkOrder, actor: User, part_name: str | None,
                        quantity_text: str | None, unit_cost_text: str | None,
                        notes: str | None = None, stock_id: str | None = None) -> WorkOrderPart:
    """A part used on a work order. Rolls into the cost reports as parts cost.
    If stock_id is given, the part is taken from that inventory place."""
    name = (part_name or "").strip()
    if not name:
        raise ValueError("Name the part.")
    try:
        quantity = float((quantity_text or "").strip())
    except ValueError:
        raise ValueError("Enter the quantity as a number, such as 2.")
    if quantity <= 0 or quantity > 100_000:
        raise ValueError("The quantity must be more than zero.")
    try:
        unit_cost = round(float((unit_cost_text or "").strip()), 2)
    except ValueError:
        raise ValueError("Enter the cost per unit as a number, such as 14.50.")
    if unit_cost < 0 or unit_cost > 10_000_000:
        raise ValueError("The cost per unit cannot be negative.")
    session.info["actor_id"] = actor.id
    stock = None
    if stock_id:
        stock = session.get(InventoryStock, stock_id)
        if stock is None or stock.property_id != wo.property_id:
            raise ValueError("Choose a stock place at this work order's property.")
        if quantity > (stock.quantity or 0):
            raise ValueError(f"Only {stock.quantity:g} in that place.")
        stock.quantity = round((stock.quantity or 0) - quantity, 2)
        session.info["change_reason"] = f"Used on {wo.number}"
    part = WorkOrderPart(work_order_id=wo.id, part_name=name[:200], quantity=quantity,
                         unit_cost=unit_cost, notes=(notes or "").strip() or None,
                         stock_id=stock.id if stock else None)
    session.add(part)
    session.flush()
    return part


def remove_work_order_part(session: Session, wo: WorkOrder, part: WorkOrderPart, actor: User) -> None:
    """Removes a part. If it came from inventory, the quantity goes back to that place."""
    session.info["actor_id"] = actor.id
    if part.stock_id:
        stock = session.get(InventoryStock, part.stock_id)
        if stock is not None:
            stock.quantity = round((stock.quantity or 0) + (part.quantity or 0), 2)
            session.info["change_reason"] = f"Part removed from {wo.number}"
    session.delete(part)


def running_timer(session: Session, user: User, wo: WorkOrder | None = None) -> TimeEntry | None:
    """The user's running Start/End timer, on one work order or on any."""
    q = select(TimeEntry).where(TimeEntry.user_id == user.id, TimeEntry.started_at.is_not(None),
                                TimeEntry.ended_at.is_(None))
    if wo is not None:
        q = q.where(TimeEntry.work_order_id == wo.id)
    return session.scalars(q.order_by(TimeEntry.started_at)).first()


def start_timer(session: Session, wo: WorkOrder, user: User, now: dt.datetime | None = None) -> TimeEntry:
    """Starts a timer. A person runs one timer at a time, so they can't leave two going by accident."""
    other = running_timer(session, user)
    if other is not None:
        raise ValueError("A timer is already running. End it before starting another.")
    now = now or local_now().replace(tzinfo=None)
    session.info["actor_id"] = user.id
    entry = TimeEntry(work_order_id=wo.id, user_id=user.id, work_date=now.date(),
                      minutes=0, started_at=now)
    price_labor(entry, user)
    session.add(entry)
    session.flush()
    return entry


def stop_timer(session: Session, wo: WorkOrder, user: User, now: dt.datetime | None = None) -> TimeEntry:
    """Ends the user's timer on this work order and works out the minutes from start to end."""
    entry = running_timer(session, user, wo)
    if entry is None:
        raise ValueError("There is no running timer on this work order.")
    now = now or local_now().replace(tzinfo=None)
    session.info["actor_id"] = user.id
    entry.ended_at = now
    entry.minutes = max(1, round((now - entry.started_at).total_seconds() / 60))
    price_labor(entry, user)
    session.flush()
    return entry


# ---------------------------------------------------------------------------
# Preventive maintenance
# ---------------------------------------------------------------------------

def _add_months(d: dt.date, months: int) -> dt.date:
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return dt.date(year, month, day)


def advance_due_date(d: dt.date, unit: str, count: int) -> dt.date:
    if unit not in INTERVAL_UNITS:
        raise ValueError("Unknown interval unit.")
    if count < 1:
        raise ValueError("Interval must be at least 1.")
    if unit == "days":
        return d + dt.timedelta(days=count)
    if unit == "weeks":
        return d + dt.timedelta(weeks=count)
    return _add_months(d, count)


def next_in_season(d: dt.date, months: frozenset[int] | None) -> dt.date:
    """The first day on or after d that falls in an allowed month (first of that month)."""
    if months is None or d.month in months:
        return d
    for step in range(1, 13):
        index = d.month - 1 + step
        month = index % 12 + 1
        if month in months:
            return dt.date(d.year + index // 12, month, 1)
    return d


def generate_due_pm(session: Session, today: dt.date | None = None,
                    actor: User | None = None) -> list[WorkOrder]:
    """Creates one work order for each active PM schedule that is due.

    Safe to run more than once a day: each schedule's next due date moves past
    today when its work order is created, so a second run creates nothing new.
    If the job was offline for several periods, one work order is created for
    the earliest missed date and the schedule catches up to the next future date.
    Seasonal schedules skip out-of-season months: a due date that falls outside
    the season moves to the start of the next in-season month without a work order.
    """
    today = today or local_today()
    pm_class = get_lookup(session, "classification", "PM")
    if pm_class is None:
        raise RuntimeError("The PM classification is missing from the lookup list.")

    created = []
    # Locks the schedule rows on databases that support it, so two runs at once can't both create the same work order.
    schedules = session.scalars(select(PMSchedule).where(
        PMSchedule.active.is_(True), PMSchedule.next_due_date <= today).with_for_update()).all()
    for s in schedules:
        months = s.run_months()
        due = next_in_season(s.next_due_date, months)
        if due != s.next_due_date:
            s.next_due_date = due
        if due > today:
            continue
        data = {
            "property_id": s.property_id,
            "building_id": s.building_id,
            "floor_id": s.floor_id,
            "unit_id": s.unit_id,
            "location_id": s.location_id,
            "asset_ids": [a.id for a in s.assets],
            "classification_id": pm_class.id,
            "priority": s.priority,
            "title": s.name,
            "description": s.description,
            "due_date": due,
            "checklist_template_id": s.checklist_template_id,
            "assignments": [],
        }
        if s.default_workgroup_id:
            data["assignments"].append(("workgroup", s.default_workgroup_id))
        if s.default_trade_id:
            data["assignments"].append(("trade", s.default_trade_id))
        wo = create_work_order(session, data, actor=None, source_pm=s)
        created.append(wo)

        nxt = next_in_season(advance_due_date(due, s.interval_unit, s.interval_count), months)
        while nxt <= today:
            nxt = next_in_season(advance_due_date(nxt, s.interval_unit, s.interval_count), months)
        s.next_due_date = nxt
        s.last_generated_at = utcnow()
    session.flush()
    return created


# ---------------------------------------------------------------------------
# Dashboard and expiry reporting
# ---------------------------------------------------------------------------

def technician_dashboard(session: Session, user: User, property_id: str | None,
                         today: dt.date | None = None) -> dict:
    today = today or local_today()
    week_end = today + dt.timedelta(days=7)
    base = visible_work_orders(user, property_id)
    open_q = base.where(WorkOrder.status.in_(OPEN_STATUSES))

    if user.role == "Technician":
        mine_ids = _current_assignment_work_order_ids(user)
        open_q = open_q.where(WorkOrder.id.in_(mine_ids))
        done_q = base.where(WorkOrder.status == "Completed").where(WorkOrder.id.in_(mine_ids))
    else:
        done_q = base.where(WorkOrder.status == "Completed")

    def run(q):
        return list(session.scalars(q))

    priority_rank = {p: i for i, p in enumerate(PRIORITIES)}

    def sort_key(wo):
        return (priority_rank.get(wo.priority, 99), wo.due_date or dt.date.max)

    overdue = sorted(run(open_q.where(WorkOrder.due_date < today)), key=sort_key)
    due_week = sorted(run(open_q.where(and_(WorkOrder.due_date >= today,
                                            WorkOrder.due_date <= week_end))), key=sort_key)
    backlog = sorted(run(open_q.where(WorkOrder.scheduled_for.is_(None))
                         .where(WorkOrder.due_date.is_(None) | (WorkOrder.due_date > week_end))),
                     key=sort_key)
    completed = list(session.scalars(done_q.order_by(WorkOrder.completed_at.desc()).limit(10)))
    return {"overdue": overdue, "due_week": due_week, "backlog": backlog, "completed": completed}


def expiring_items(session: Session, property_ids: list[str] | None, days: int = 60,
                   today: dt.date | None = None) -> list[dict]:
    """Warranties, regulated certificates, inspections, and vendor paperwork that
    are expired or expire within the window."""
    today = today or local_today()
    horizon = today + dt.timedelta(days=days)
    items = []

    asset_q = select(Asset).where(Asset.active.is_(True))
    if property_ids is not None:
        asset_q = asset_q.where(Asset.property_id.in_(property_ids))
    for a in session.scalars(asset_q):
        for label, value in (("Warranty", a.warranty_expires),
                             ("Certificate", a.certificate_expires),
                             ("Inspection due", a.inspection_due)):
            if value and value <= horizon:
                items.append({"kind": label, "name": a.name, "date": value,
                              "link": f"/assets/{a.id}", "expired": value < today})

    for v in session.scalars(select(Vendor).where(Vendor.active.is_(True))):
        for label, value in (("Vendor license", v.license_expires),
                             ("Vendor insurance", v.insurance_expires)):
            if value and value <= horizon:
                items.append({"kind": label, "name": v.company_name, "date": value,
                              "link": f"/vendors/{v.id}", "expired": value < today})
    items.sort(key=lambda i: i["date"])
    return items


def change_occupancy(session: Session, unit: Unit, status: str, actor: User):
    if status not in OCCUPANCY_STATUSES:
        raise ValueError("Unknown occupancy status.")
    unit.occupancy_status = status
    unit.occupancy_updated_at = utcnow()
    session.info["actor_id"] = actor.id
    session.flush()


# ---- Service requests -------------------------------------------------------

def next_request_number(session: Session, property_id: str) -> str:
    return next_number(session, property_id, "RQ", "RQ")


def _checked_location(session: Session, prop: Property, data: dict) -> dict:
    """Takes the building/floor/unit/room the requester picked and checks they fit together.

    The most specific choice wins, and every broader level it implies must match
    what was picked. A mismatch (say, a unit from a different floor) is refused.
    """
    picked = {key: (data.get(key) or None) for key in ("building_id", "floor_id", "unit_id", "location_id")}
    if not any(picked.values()):
        return resolve_scope(session, property_id=prop.id)
    scope = resolve_scope(session, property_id=prop.id, **picked)
    if scope["property_id"] != prop.id:
        raise ValueError("That location isn't in the property you chose.")
    for key, value in picked.items():
        broader = key.replace("_id", "")
        if value and scope.get(key) != value:
            raise ValueError(f"The {broader} you picked doesn't match the rest of the location. "
                             "Start again from the building.")
    return scope


def _review_reason(session: Session, scope: dict, email: str) -> str | None:
    """Why a public request needs a manager to check it first, or None.

    Open unit picking stays on the public form. A request for a unit is held for review when the
    unit is marked vacant, or when this requester has no accepted earlier request for that unit.
    Common-area requests are not held: they are not tied to one tenant.
    """
    unit_id = scope.get("unit_id")
    if not unit_id:
        return None
    unit = session.get(Unit, unit_id)
    if unit is None:
        return "Unit not found"
    if unit.occupancy_status == "Vacant":
        return f"Unit {unit.unit_number} is marked vacant"
    earlier = session.scalars(select(ServiceRequest.id).where(
        ServiceRequest.unit_id == unit_id, ServiceRequest.status == "Accepted",
        sa_func.lower(ServiceRequest.requester_email) == email.lower()).limit(1)).first()
    if earlier is None:
        return f"No earlier accepted request from this requester for unit {unit.unit_number}"
    return None


def create_request(session: Session, data: dict) -> ServiceRequest:
    """Records a request from the public form. Nothing becomes a work order here."""
    name = (data.get("requester_name") or "").strip()
    email = (data.get("requester_email") or "").strip()
    title = (data.get("title") or "").strip()
    description = (data.get("description") or "").strip()
    if not name:
        raise ValueError("Please enter your name.")
    domain = email.rsplit("@", 1)[-1] if "@" in email else ""
    if "@" not in email or "." not in domain:
        raise ValueError("Please enter a valid email address so we can update you.")
    if not title:
        raise ValueError("Please give the problem a short title.")
    if not description:
        raise ValueError("Please describe the problem.")
    where_error = "Choose where the problem is from the list."
    if not (data.get("where") or "").strip():
        raise ValueError(where_error)
    try:
        scope = scope_from_choice(session, data["where"])
    except ValueError:
        raise ValueError(where_error)
    prop = session.get(Property, scope["property_id"])
    if prop is None or not prop.active:
        raise ValueError(where_error)
    pinned = (data.get("property_code") or "").strip().upper()
    if pinned and prop.code != pinned:
        raise ValueError("That location is not part of this property's request form. Pick it from the list again.")
    urgency = data.get("urgency") if data.get("urgency") in ("Emergency", "High", "Normal") else "Normal"
    permission = data.get("permission_to_enter")
    req = ServiceRequest(
        number=next_request_number(session, scope["property_id"]), **scope,
        area=(data.get("area") or "").strip() or None,
        requester_name=name, requester_email=email,
        requester_phone=(data.get("requester_phone") or "").strip() or None,
        title=title[:200], description=description, urgency=urgency,
        permission_to_enter=permission if permission in ("Yes", "No", "Call first") else None,
        status="New",
    )
    reason = _review_reason(session, scope, email)
    req.needs_review = reason is not None
    req.review_reason = reason
    session.add(req)
    session.flush()
    return req


def accept_request(session: Session, req: ServiceRequest, actor: User, classification_id: str,
                   priority: str, assignee: tuple | None = None, due_date=None) -> WorkOrder:
    """Turns a new request into a work order and records the decision."""
    if req.status != "New":
        raise ValueError("This request has already been decided.")
    if not classification_id:
        raise ValueError("Choose a classification for the work order.")
    lines = [req.description, "",
             f"Reported by {req.requester_name} ({req.requester_email}"
             + (f", {req.requester_phone}" if req.requester_phone else "") + ")"]
    if req.area:
        lines.append(f"Area: {req.area}")
    if req.permission_to_enter:
        lines.append(f"Permission to enter: {req.permission_to_enter}")
    where = next(f"{kind}:{value}" for kind, value in (
        ("location", req.location_id), ("unit", req.unit_id), ("floor", req.floor_id),
        ("building", req.building_id), ("property", req.property_id)) if value)
    source = get_lookup(session, "request_source", "Tenant portal")
    wo = create_work_order(session, {
        "where": where,
        "classification_id": classification_id,
        "priority": priority or req.urgency,
        "title": req.title,
        "description": "\n".join(lines),
        "requested_by": req.requester_name,
        "request_source_id": source.id if source else None,
        "due_date": due_date,
        "tenant_entry_notes": req.permission_to_enter if req.permission_to_enter else None,
        "assignments": [assignee] if assignee else [],
    }, actor)
    req.status = "Accepted"
    req.work_order_id = wo.id
    req.decided_by_id = actor.id
    req.decided_at = utcnow()
    return wo


def reject_request(session: Session, req: ServiceRequest, actor: User, reason: str) -> None:
    """Declines a request. A reason is required because the requester is told it."""
    if req.status != "New":
        raise ValueError("This request has already been decided.")
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("Enter a reason. The requester will see it.")
    req.status = "Rejected"
    req.reject_reason = reason
    req.decided_by_id = actor.id
    req.decided_at = utcnow()


# ---- Barcodes, QR codes and spare parts -----------------------------------

from dataclasses import dataclass  # noqa: E402
from sqlalchemy import delete as _sa_delete  # noqa: E402

ENTITY_KIND_LABELS = {
    "asset": "Asset", "location": "Room or area", "unit": "Unit",
    "inventory": "Inventory item", "work_order": "Work order",
}
_CODE_MAX = 200


def normalize_code(value: str | None) -> str:
    value = (value or "").strip()
    if not value:
        raise ValueError("Enter or scan a code.")
    if len(value) > _CODE_MAX:
        raise ValueError("That code is too long.")
    return value


def entity_model(kind: str):
    models = {"asset": Asset, "location": Location, "unit": Unit,
              "inventory": InventoryItem, "work_order": WorkOrder}
    if kind not in models:
        raise ValueError("Choose what this code belongs to.")
    return models[kind]


def load_entity(session: Session, kind: str, entity_id: str | None):
    if not entity_id:
        return None
    return session.get(entity_model(kind), entity_id)


def entity_label(kind: str, entity) -> str:
    if kind == "unit":
        return f"Unit {entity.unit_number}"
    if kind == "work_order":
        return f"Work order {entity.number}: {entity.title}"
    return entity.name


def _can_see_entity(session: Session, user: User, kind: str, entity) -> bool:
    if kind == "work_order":
        return can_view_work_order(session, user, entity)
    return can_see_property(user, entity.property_id)


def find_code(session: Session, value: str) -> Code | None:
    return session.scalar(select(Code).where(Code.value == value))


def codes_for(session: Session, kind: str, entity_id: str | None) -> list[Code]:
    if kind not in ENTITY_KIND_LABELS or not entity_id:
        return []
    return list(session.scalars(select(Code).where(
        Code.entity_type == kind, Code.entity_id == entity_id).order_by(Code.created_at)))


@dataclass
class CodeLookup:
    status: str          # "linked", "hidden" (exists, but not visible to this person), or "unlinked"
    code: object = None
    kind: str | None = None
    entity: object = None
    label: str | None = None


def lookup_code(session: Session, user: User, value: str) -> CodeLookup:
    code = find_code(session, value)
    if code is None:
        return CodeLookup("unlinked")
    entity = load_entity(session, code.entity_type, code.entity_id)
    if entity is None:
        # The record was removed; drop the stale code so the value can be reused.
        session.delete(code)
        session.commit()
        return CodeLookup("unlinked")
    if not _can_see_entity(session, user, code.entity_type, entity):
        return CodeLookup("hidden", code=code)
    return CodeLookup("linked", code=code, kind=code.entity_type, entity=entity,
                      label=entity_label(code.entity_type, entity))


def attach_code(session: Session, user: User, value: str, kind: str, entity_id: str | None,
                code_format: str | None = None) -> Code:
    value = normalize_code(value)
    entity = load_entity(session, kind, entity_id)
    if entity is None or not _can_see_entity(session, user, kind, entity):
        raise ValueError("That record isn't available to you.")
    if not can_manage_property(session, user, entity.property_id):
        raise ValueError("Only a manager or administrator can link codes.")
    existing = find_code(session, value)
    if existing is not None:
        if existing.entity_type == kind and existing.entity_id == entity.id:
            raise ValueError("This code is already linked to this record.")
        owner = load_entity(session, existing.entity_type, existing.entity_id)
        if owner is not None and _can_see_entity(session, user, existing.entity_type, owner):
            raise ValueError(f"This code is already linked to {entity_label(existing.entity_type, owner)}. "
                             "A code belongs to one record only.")
        raise ValueError("This code is already linked to another record. A code belongs to one record only.")
    code = Code(value=value, code_format=code_format, entity_type=kind, entity_id=entity.id,
                property_id=entity.property_id)
    session.add(code)
    session.commit()
    return code


def remove_code(session: Session, user: User, code_id: str) -> None:
    code = session.get(Code, code_id)
    if code is None:
        raise ValueError("That code no longer exists.")
    if not can_manage_property(session, user, code.property_id):
        raise ValueError("Only a manager or administrator can remove codes.")
    session.delete(code)
    session.commit()


def link_targets(session: Session, user: User, limit: int = 300) -> list[tuple[str, list[tuple[str, str]]]]:
    """Records a scanned code can be linked to, grouped for a dropdown: (group, [(value, label)])."""
    prop_ids = visible_property_ids(user)

    def scoped(query, model):
        return query if prop_ids is None else query.where(model.property_id.in_(prop_ids))

    assets = session.scalars(scoped(select(Asset).where(Asset.active.is_(True)).order_by(Asset.name), Asset)
                             .limit(limit))
    rooms = session.scalars(scoped(select(Location).where(Location.active.is_(True)).order_by(Location.name),
                                   Location).limit(limit))
    units = session.scalars(scoped(select(Unit).where(Unit.active.is_(True))
                                   .order_by(Unit.sort_key, Unit.unit_number), Unit).limit(limit))
    items = session.scalars(scoped(select(InventoryItem).where(InventoryItem.active.is_(True))
                                   .order_by(InventoryItem.name), InventoryItem).limit(limit))
    orders = session.scalars(visible_work_orders(user).order_by(WorkOrder.created_at.desc()).limit(limit))
    return [
        ("Assets", [(f"asset:{a.id}", a.name) for a in assets]),
        ("Rooms and areas", [(f"location:{r.id}", r.name) for r in rooms]),
        ("Units", [(f"unit:{u.id}", f"Unit {u.unit_number}") for u in units]),
        ("Inventory items", [(f"inventory:{i.id}", i.name) for i in items]),
        ("Work orders", [(f"work_order:{w.id}", f"{w.number} · {w.title}") for w in orders]),
    ]


# ---- Spare parts stock -----------------------------------------------------

def total_on_hand(item: InventoryItem, session: Session) -> float:
    rows = session.scalars(select(InventoryStock).where(InventoryStock.item_id == item.id))
    return round(sum(r.quantity or 0 for r in rows), 2)


def stock_value(item: InventoryItem, session: Session) -> float:
    rows = session.scalars(select(InventoryStock).where(InventoryStock.item_id == item.id))
    return round(sum((r.quantity or 0) * (r.unit_price or 0) for r in rows), 2)


def check_stock_place(session: Session, item: InventoryItem, location_id: str | None) -> None:
    if location_id:
        loc = session.get(Location, location_id)
        if loc is None or loc.property_id != item.property_id:
            raise ValueError("Choose a room or area at this property.")


def can_see_entity(session: Session, user: User, kind: str, entity) -> bool:
    return _can_see_entity(session, user, kind, entity)


def generate_code(session: Session, user: User, kind: str, entity_id: str | None) -> Code:
    """Makes a new code value for a record and links it. Values look like MMB-3F9A21C4."""
    import secrets
    entity = load_entity(session, kind, entity_id)
    if entity is None or not _can_see_entity(session, user, kind, entity):
        raise ValueError("That record isn't available to you.")
    if not can_manage_property(session, user, entity.property_id):
        raise ValueError("Only a manager or administrator can add codes.")
    for _ in range(20):
        value = "MMB-" + secrets.token_hex(4).upper()
        if find_code(session, value) is None:
            break
    else:
        raise ValueError("Could not make a unique code. Try again.")
    code = Code(value=value, code_format="generated", entity_type=kind, entity_id=entity.id,
                property_id=entity.property_id)
    session.add(code)
    session.commit()
    return code


def qr_svg(value: str) -> str:
    """A QR code as inline SVG, with a medium error-correction level so a slightly damaged label still reads."""
    import segno
    return segno.make(value, error="m").svg_inline(scale=4, border=2, dark="#000000", light=None)


def barcode_svg(value: str) -> str | None:
    """A Code 128 barcode as inline SVG, or None if the value can't be written in Code 128."""
    import io as _io
    import barcode
    from barcode.writer import SVGWriter
    try:
        buf = _io.BytesIO()
        barcode.get("code128", value, writer=SVGWriter()).write(
            buf, options={"module_height": 14.0, "font_size": 9, "text_distance": 4, "quiet_zone": 3})
    except Exception:
        return None
    return buf.getvalue().decode("utf-8")


def _can_change_time(session: Session, actor: User, entry: TimeEntry) -> bool:
    """The person who logged the time, or a manager or administrator at the work order's property."""
    if entry.user_id == actor.id:
        return True
    wo = session.get(WorkOrder, entry.work_order_id)
    return wo is not None and can_manage_property(session, actor, wo.property_id)


def update_time_entry(session: Session, entry: TimeEntry, actor: User, work_date: dt.date,
                      minutes: int, notes: str | None) -> TimeEntry:
    """Changes a logged time entry. Its hourly rate stays as it was when logged; the cost is recalculated."""
    if not _can_change_time(session, actor, entry):
        raise ValueError("Only the person who logged this time, or a manager, can change it.")
    if entry.ended_at is None and entry.started_at is not None:
        raise ValueError("End the timer before changing this entry.")
    if minutes <= 0 or minutes > 24 * 60:
        raise ValueError("Enter a time between 1 minute and 24 hours.")
    session.info["actor_id"] = actor.id
    entry.work_date = work_date
    entry.minutes = minutes
    entry.notes = (notes or "").strip() or None
    entry.labor_cost = round(minutes / 60 * entry.hourly_rate, 2) if entry.hourly_rate else 0.0
    return entry


def delete_time_entry(session: Session, entry: TimeEntry, actor: User) -> None:
    if not _can_change_time(session, actor, entry):
        raise ValueError("Only the person who logged this time, or a manager, can delete it.")
    if entry.ended_at is None and entry.started_at is not None:
        raise ValueError("End the timer before deleting this entry.")
    session.info["actor_id"] = actor.id
    session.delete(entry)


# ---- Edits made from list screens (inline cells and bulk actions) ----
# They use the same rules as the detail pages: status changes go through set_status, and closing
# goes through complete_work_order. Only the keys given in `changes` are touched.

def update_work_order(session: Session, wo: WorkOrder, actor: User, changes: dict) -> None:
    """Changes status, priority or due date on one work order. Raises ValueError with a plain reason."""
    if "priority" in changes:
        if changes["priority"] not in PRIORITIES:
            raise ValueError("Unknown priority.")
        wo.priority = changes["priority"]
    if "due_date" in changes:
        wo.due_date = changes["due_date"]
    if "status" in changes and changes["status"] != wo.status:
        set_status(session, wo, changes["status"], actor)
    wo.updated_by_id = actor.id
    session.info["actor_id"] = actor.id
    session.flush()


def update_pm_schedule(session: Session, schedule, changes: dict) -> None:
    """Changes frequency (interval_count and interval_unit together), priority or on/off."""
    if "interval_count" in changes or "interval_unit" in changes:
        count = changes.get("interval_count", schedule.interval_count)
        unit = changes.get("interval_unit", schedule.interval_unit)
        if unit not in INTERVAL_UNITS or count < 1:
            raise ValueError("Enter an interval of at least 1 day, week, or month.")
        schedule.interval_count, schedule.interval_unit = count, unit
    if "priority" in changes:
        if changes["priority"] not in PRIORITIES:
            raise ValueError("Unknown priority.")
        schedule.priority = changes["priority"]
    if "active" in changes:
        schedule.active = bool(changes["active"])
    if "next_due_date" in changes:
        if not isinstance(changes["next_due_date"], dt.date):
            raise ValueError("Enter the next run date as a date.")
        schedule.next_due_date = changes["next_due_date"]
    session.flush()


def owner_summary(session: Session, user: User, property_id: str | None, month_start: dt.date,
                  today: dt.date | None = None) -> dict:
    """Figures for an owner's monthly page: work finished, on time, how long it took, what it cost."""
    today = today or local_today()

    def count(q):
        return session.scalar(select(sa_func.count()).select_from(q.subquery())) or 0

    month_end = (month_start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)  # first day of next month
    base = visible_work_orders(user, property_id)
    start_dt = dt.datetime.combine(month_start, dt.time.min)
    end_dt = dt.datetime.combine(month_end, dt.time.min)
    done = list(session.scalars(base.where(WorkOrder.status == "Completed",
                                           WorkOrder.completed_at >= start_dt,
                                           WorkOrder.completed_at < end_dt)))
    on_time = sum(1 for w in done if w.due_date is None or w.completed_at.date() <= w.due_date)
    days = [(w.completed_at - w.created_at).total_seconds() / 86400 for w in done if w.created_at and w.completed_at]
    open_q = base.where(WorkOrder.status.in_(OPEN_STATUSES))
    cost_rows = list(session.scalars(select(WorkOrderCost).where(
        WorkOrderCost.cost_date >= month_start, WorkOrderCost.cost_date < month_end,
        WorkOrderCost.work_order_id.in_(base.with_only_columns(WorkOrder.id)))))
    wo_unit = {w.id: w.unit_id for w in session.scalars(base.where(
        WorkOrder.id.in_([c.work_order_id for c in cost_rows] or [""])))}
    unit_labels = {}
    by_unit: dict[str, float] = {}
    for c in cost_rows:
        unit_id = wo_unit.get(c.work_order_id)
        if unit_id not in unit_labels:
            unit = session.get(Unit, unit_id) if unit_id else None
            unit_labels[unit_id] = f"Unit {unit.unit_number}" if unit else "Building-wide or no unit"
        by_unit[unit_labels[unit_id]] = by_unit.get(unit_labels[unit_id], 0) + (c.amount or 0)
    prop_ids = [property_id] if property_id else visible_property_ids(user)
    expiring = expiring_items(session, prop_ids, days=60, today=today)
    return {
        "month_start": month_start,
        "done_count": len(done),
        "on_time_pct": round(100 * on_time / len(done)) if done else None,
        "avg_days": round(sum(days) / len(days), 1) if days else None,
        "overdue_now": count(open_q.where(WorkOrder.due_date < today)),
        "open_count": count(open_q),
        "emergencies_open": count(open_q.where(WorkOrder.priority == "Emergency")),
        "cost_total": round(sum(by_unit.values()), 2),
        "cost_by_unit": sorted(by_unit.items(), key=lambda kv: -kv[1]),
        "expired": sum(1 for i in expiring if i["expired"]),
        "expiring_soon": sum(1 for i in expiring if not i["expired"]),
    }
