"""Versioned data migrations.

Adding a nullable column or a new table is handled automatically at startup (create_all and
_add_missing_columns). Anything that changes existing data, such as filling in a new column from
other rows, or adding a unique index, is a numbered migration here. Each one runs once, in order,
and is recorded in the schema_version table. Migrations must be safe to run on an empty database.

To add one: append a function with @migration(next_number, "what it does") and keep it idempotent.
Never edit a migration that has already shipped; write a new one instead.
"""
import datetime as dt
import json
import re

from sqlalchemy import text

MIGRATIONS: list[tuple[int, str, callable]] = []

# Tables that carry a property_id and can appear in the audit log.
_PROPERTY_TABLES = ("work_orders", "buildings", "floors", "units", "locations", "assets", "pm_schedules",
                    "requests", "time_entries", "work_order_costs", "work_order_parts",
                    "work_order_assignments", "work_order_checklist_items", "documents")
# Child tables whose property comes from their work order.
_FROM_WORK_ORDER = ("time_entries", "work_order_costs", "work_order_parts", "work_order_assignments",
                    "work_order_checklist_items")
# Document parent types and the table holding each parent's property_id.
_DOCUMENT_PARENTS = {"building": "buildings", "floor": "floors", "unit": "units", "location": "locations",
                     "asset": "assets", "pm_schedule": "pm_schedules", "work_order": "work_orders"}


def migration(version: int, name: str):
    def wrap(fn):
        MIGRATIONS.append((version, name, fn))
        return fn
    return wrap


def make_code(name: str, taken: set[str]) -> str:
    """A short code from a property's first word, e.g. 'The Ranstead' -> RANS, 'Oak Court' -> OAK.
    Unique within `taken`; a number is added if needed."""
    words = re.sub(r"^(the|a|an)\s+", "", (name or "").strip(), flags=re.I).split()
    letters = re.sub(r"[^A-Za-z]", "", words[0] if words else "").upper()
    base = letters[:4] or "PROP"
    code, n = base, 2
    while code in taken:
        code = f"{base}{n}"
        n += 1
    return code


def run(engine) -> list[str]:
    """Runs every migration that has not run yet. Returns the names of the ones that ran."""
    ran = []
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL, "
            "applied_at VARCHAR(40) NOT NULL)"))
        applied = {row[0] for row in conn.execute(text("SELECT version FROM schema_version"))}
    for version, name, fn in sorted(MIGRATIONS, key=lambda m: m[0]):
        if version in applied:
            continue
        with engine.begin() as conn:
            fn(conn)
            conn.execute(text("INSERT INTO schema_version (version, name, applied_at) VALUES (:v, :n, :t)"),
                         {"v": version, "n": name, "t": dt.datetime.now(dt.timezone.utc).isoformat()})
        ran.append(f"{version}: {name}")
    return ran


@migration(1, "Multi-property foundation: property codes, property links on records, document and history links")
def _multi_property_foundation(conn):
    # 1. Every property gets a short code for record numbers.
    taken = {row[0] for row in conn.execute(text("SELECT code FROM properties WHERE code IS NOT NULL"))}
    for pid, name in conn.execute(text("SELECT id, name FROM properties WHERE code IS NULL")).all():
        code = make_code(name, taken)
        taken.add(code)
        conn.execute(text("UPDATE properties SET code = :c WHERE id = :i"), {"c": code, "i": pid})
    conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_properties_code ON properties (code)"))

    # 2. Child records take the property of their work order.
    for table in _FROM_WORK_ORDER:
        conn.execute(text(
            f"UPDATE {table} SET property_id = (SELECT w.property_id FROM work_orders w "
            f"WHERE w.id = {table}.work_order_id) WHERE property_id IS NULL"))

    # 3. Documents take the property of their parent.
    conn.execute(text("UPDATE documents SET property_id = parent_id WHERE parent_type = 'property' "
                      "AND property_id IS NULL"))
    for parent_type, table in _DOCUMENT_PARENTS.items():
        conn.execute(text(
            f"UPDATE documents SET property_id = (SELECT p.property_id FROM {table} p WHERE p.id = documents.parent_id) "
            f"WHERE parent_type = :t AND property_id IS NULL"), {"t": parent_type})

    # 4. Change history takes the property of the record it describes, while that record still exists.
    conn.execute(text("UPDATE change_history SET property_id = record_id WHERE table_name = 'properties' "
                      "AND property_id IS NULL"))
    for table in _PROPERTY_TABLES:
        conn.execute(text(
            f"UPDATE change_history SET property_id = (SELECT x.property_id FROM {table} x "
            f"WHERE x.id = change_history.record_id) WHERE table_name = :t AND property_id IS NULL"),
            {"t": table})

    # 5. Archived records: the property is in the snapshot, or can be found through the work order.
    for row_id, table_name, record_id, snapshot in conn.execute(text(
            "SELECT id, table_name, record_id, snapshot FROM archived_records WHERE property_id IS NULL")).all():
        pid = record_id if table_name == "properties" else None
        try:
            fields = json.loads(snapshot or "{}").get("fields", {})
        except ValueError:
            fields = {}
        pid = pid or fields.get("property_id")
        if not pid and fields.get("work_order_id"):
            pid = conn.execute(text("SELECT property_id FROM work_orders WHERE id = :i"),
                               {"i": fields["work_order_id"]}).scalar()
        if pid:
            conn.execute(text("UPDATE archived_records SET property_id = :p WHERE id = :i"), {"p": pid, "i": row_id})


@migration(2, "Several assets per PM schedule and work order: copy each existing asset into the link tables")
def _link_existing_assets(conn):
    conn.execute(text(
        "INSERT INTO pm_schedule_assets (schedule_id, asset_id) "
        "SELECT s.id, s.asset_id FROM pm_schedules s WHERE s.asset_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM pm_schedule_assets x "
        "WHERE x.schedule_id = s.id AND x.asset_id = s.asset_id)"))
    conn.execute(text(
        "INSERT INTO work_order_assets (work_order_id, asset_id) "
        "SELECT w.id, w.asset_id FROM work_orders w WHERE w.asset_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM work_order_assets x "
        "WHERE x.work_order_id = w.id AND x.asset_id = w.asset_id)"))
