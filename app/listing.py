"""List screens the person can configure: which columns show, and sorting by column header.

Each list has a fixed set of columns defined here. A person's choice is saved per user (ListView).
Sorting only uses the expressions listed here, so a URL cannot order by anything else.
"""
import json

from flask import url_for
from sqlalchemy import case, select

from .models import (
    PRIORITIES, ArchivedRecord, Asset, ChangeHistory, ChecklistTemplate, InventoryItem, ListView, PMSchedule,
    ServiceRequest,
    Unit, User, Vendor, WorkOrder, WorkOrderCost,
)


def _rank(column):
    """Sorts priorities by urgency (Emergency first), not alphabetically."""
    return case({value: i for i, value in enumerate(PRIORITIES)}, value=column, else_=len(PRIORITIES))


# list key -> title and columns: (key, label, shown by default, sort expression or None)
LISTS = {
    "work_orders": {
        "title": "Work orders", "endpoint": "main.work_orders",
        "columns": [
            ("number", "Number", True, WorkOrder.number),
            ("priority", "Priority", True, _rank(WorkOrder.priority)),
            ("work", "Work", True, WorkOrder.title),
            ("classification", "Classification", False, None),
            ("where", "Where", True, None),
            ("due", "Due", True, WorkOrder.due_date),
            ("status", "Status", True, WorkOrder.status),
            ("created", "Created", False, WorkOrder.created_at),
        ],
    },
    "pm_schedules": {
        "title": "PM schedules", "endpoint": "main.pm_schedules",
        "columns": [
            ("name", "Schedule", True, PMSchedule.name),
            ("where", "Where", True, None),
            ("every", "Every", True, None),
            ("runs", "Runs", True, None),
            ("last_run", "Last run", True, PMSchedule.last_generated_at),
            ("next_run", "Next run", True, PMSchedule.next_due_date),
            ("priority", "Priority", True, _rank(PMSchedule.priority)),
            ("status", "Status", True, PMSchedule.active),
        ],
    },
    "units": {
        "title": "Units", "endpoint": "main.units",
        "columns": [
            ("building", "Building", True, None),
            ("floor", "Floor", True, None),
            ("unit", "Unit", True, Unit.sort_key),
            ("occupancy", "Occupancy", True, Unit.occupancy_status),
            ("open_work", "Open work", True, None),
        ],
    },
    "assets": {
        "title": "Assets", "endpoint": "main.assets",
        "columns": [
            ("asset", "Asset", True, Asset.name),
            ("type", "Type", True, None),
            ("where", "Where", True, None),
            ("install", "Installed", False, Asset.install_date),
            ("warranty", "Warranty expires", True, Asset.warranty_expires),
            ("inspection", "Inspection due", True, Asset.inspection_due),
            ("certificate", "Certificate expires", False, Asset.certificate_expires),
        ],
    },
    "checklists": {
        "title": "Checklists", "endpoint": "main.checklists",
        "columns": [
            ("name", "Checklist", True, ChecklistTemplate.name),
            ("property", "Property", True, None),
            ("items", "Items", True, None),
            ("used", "Used on", False, None),
            ("status", "Status", True, ChecklistTemplate.active),
            ("description", "Description", False, ChecklistTemplate.description),
        ],
    },
    "vendors": {
        "title": "Vendors", "endpoint": "main.vendors",
        "columns": [
            ("company", "Company", True, Vendor.company_name),
            ("contact", "Contact", False, Vendor.contact_name),
            ("trades", "Trades", True, None),
            ("license", "License expires", True, Vendor.license_expires),
            ("insurance", "Insurance expires", True, Vendor.insurance_expires),
            ("status", "Status", True, Vendor.status),
        ],
    },
    "inventory": {
        "title": "Inventory", "endpoint": "main.inventory",
        "columns": [
            ("item", "Item", True, InventoryItem.name),
            ("number", "Item number", True, InventoryItem.item_number),
            ("description", "Description", False, InventoryItem.description),
            ("on_hand", "On hand", True, None),
            ("minimum", "Minimum", True, InventoryItem.minimum_quantity),
            ("reorder", "Reorder", True, None),
        ],
    },
    "requests": {
        "title": "Requests", "endpoint": "main.requests_queue",
        "columns": [
            ("number", "Number", True, ServiceRequest.number),
            ("received", "Received", True, ServiceRequest.created_at),
            ("requester", "Requester", False, ServiceRequest.requester_name),
            ("problem", "Problem", True, ServiceRequest.title),
            ("where", "Where", True, None),
            ("urgency", "Urgency", True, ServiceRequest.urgency),
            ("status", "Status", True, ServiceRequest.status),
        ],
    },
    "users": {
        "title": "Users", "endpoint": "main.users",
        "columns": [
            ("name", "Name", True, User.display_name),
            ("role", "Role", True, User.role),
            ("workgroups", "Workgroups", True, None),
            ("properties", "Properties", True, None),
            ("active", "Active", True, User.active),
        ],
    },
    "archive": {
        "title": "Archive", "endpoint": "main.archive",
        "columns": [
            ("deleted", "Deleted", True, ArchivedRecord.archived_at),
            ("by", "Deleted by", True, None),
            ("record", "Record", True, ArchivedRecord.label),
            ("table", "Table", True, ArchivedRecord.table_name),
        ],
    },
    "audit_log": {
        "title": "Audit log", "endpoint": "main.audit_log",
        "columns": [
            ("when", "When (UTC)", True, ChangeHistory.changed_at),
            ("who", "Who", True, None),
            ("record", "Record", True, ChangeHistory.record_label),
            ("table", "Table", True, ChangeHistory.table_name),
            ("field", "Field", True, None),
            ("old", "Old value", True, None),
            ("new", "New value", True, None),
        ],
    },
    "tenant_charges": {
        "title": "Tenant charges", "endpoint": "main.tenant_charges",
        "columns": [
            ("date", "Date", True, WorkOrderCost.cost_date),
            ("work_order", "Work order", True, None),
            ("description", "Description", True, WorkOrderCost.description),
            ("charge_to", "Charge to", True, WorkOrderCost.charge_to),
            ("amount", "Amount", True, WorkOrderCost.amount),
            ("status", "Status", True, WorkOrderCost.charge_status),
        ],
    },
}


def _defs(list_key):
    return LISTS[list_key]["columns"]


def choices(list_key):
    """(key, label) for every column, for the Columns picker."""
    return [(key, label) for key, label, _default, _expr in _defs(list_key)]


def default_keys(list_key):
    return [key for key, _label, default, _expr in _defs(list_key) if default]


def shown_columns(session, user, list_key) -> list[str]:
    """The columns this person sees, in the list's fixed order."""
    row = session.scalar(select(ListView).where(ListView.user_id == user.id, ListView.list_key == list_key))
    if row is None:
        return default_keys(list_key)
    try:
        saved = set(json.loads(row.columns))
    except ValueError:
        return default_keys(list_key)
    keys = [key for key, *_ in _defs(list_key) if key in saved]
    return keys or default_keys(list_key)


def save_shown_columns(session, user, list_key, keys) -> None:
    """Saves the columns to show. At least one column must stay on."""
    valid = {key for key, *_ in _defs(list_key)}
    chosen = [key for key, *_ in _defs(list_key) if key in set(keys) & valid]
    if not chosen:
        raise ValueError("Keep at least one column on the list.")
    row = session.scalar(select(ListView).where(ListView.user_id == user.id, ListView.list_key == list_key))
    if row is None:
        row = ListView(user_id=user.id, list_key=list_key)
        session.add(row)
    row.columns = json.dumps(chosen)
    session.flush()


def reset_shown_columns(session, user, list_key) -> None:
    row = session.scalar(select(ListView).where(ListView.user_id == user.id, ListView.list_key == list_key))
    if row is not None:
        session.delete(row)
        session.flush()


def _sort_choice(list_key, args):
    """(column key, descending) if the request sorts by a sortable column, else (None, False)."""
    key = args.get("sort")
    for col_key, _label, _default, expr in _defs(list_key):
        if col_key == key and expr is not None:
            return key, args.get("dir") == "desc"
    return None, False


def apply_sort(list_key, query, args, default_order):
    """Orders a query by the chosen column, then by the list's usual order to break ties."""
    key, desc = _sort_choice(list_key, args)
    query = query.order_by(None)  # replace the list's own order, so the chosen column comes first
    if key is None:
        return query.order_by(*default_order)
    expr = next(e for k, _l, _d, e in _defs(list_key) if k == key)
    return query.order_by(expr.desc() if desc else expr.asc(), *default_order)


def header_cells(list_key, shown, args, endpoint):
    """One entry per shown column: label, sort link (None if not sortable) and current direction."""
    current, desc = _sort_choice(list_key, args)
    base = {k: v for k, v in args.items() if k not in ("sort", "dir", "page")}
    cells = []
    for key, label, _default, expr in _defs(list_key):
        if key not in shown:
            continue
        if expr is None:
            cells.append({"key": key, "label": label, "url": None, "dir": None})
            continue
        if key == current:
            next_dir, mark = ("asc" if desc else "desc"), ("desc" if desc else "asc")
        else:
            next_dir, mark = "asc", None
        cells.append({"key": key, "label": label, "dir": mark,
                      "url": url_for(endpoint, **base, sort=key, dir=next_dir)})
    return cells
