"""Report data sources: the fields each source offers, and how each row's values are loaded.

Each field has a key, a label and a kind (text, number, date, yes_no). Cost fields are marked
cost=True and are offered only to administrators and managers. Only the fields listed here can be
used in a report, so a report can never reach data the app does not already show on its pages.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .. import services
from ..models import (
    OPEN_STATUSES, Asset, Building, Floor, Location, PMSchedule, Property, TimeEntry, Unit,
    WorkOrder, WorkOrderCost, WorkOrderPart, work_order_assets,
)


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str                # text, number, date, yes_no
    cost: bool = False


SOURCES = {
    "work_orders": {
        "label": "Work orders",
        "fields": [
            Field("number", "Number", "text"),
            Field("title", "Title", "text"),
            Field("status", "Status", "text"),
            Field("priority", "Priority", "text"),
            Field("property", "Property", "text"),
            Field("building", "Building", "text"),
            Field("floor", "Floor", "text"),
            Field("unit", "Unit", "text"),
            Field("location", "Location", "text"),
            Field("asset", "Asset", "text"),
            Field("classification", "Classification", "text"),
            Field("opened_date", "Opened", "date"),
            Field("due_date", "Due date", "date"),
            Field("completed_date", "Completed", "date"),
            Field("days_open", "Days open", "number"),
            Field("days_to_complete", "Days to complete", "number"),
            Field("is_overdue", "Overdue", "yes_no"),
            Field("is_on_time", "On time", "yes_no"),
            Field("labor_cost", "Labor cost", "number", cost=True),
            Field("vendor_cost", "Vendor cost", "number", cost=True),
            Field("misc_cost", "Miscellaneous cost", "number", cost=True),
            Field("parts_cost", "Parts cost", "number", cost=True),
            Field("total_cost", "Total cost", "number", cost=True),
        ],
    },
    "assets": {
        "label": "Assets",
        "fields": [
            Field("name", "Name", "text"),
            Field("asset_type", "Type", "text"),
            Field("make", "Make", "text"),
            Field("model", "Model", "text"),
            Field("serial_number", "Serial number", "text"),
            Field("property", "Property", "text"),
            Field("building", "Building", "text"),
            Field("floor", "Floor", "text"),
            Field("unit", "Unit", "text"),
            Field("location", "Location", "text"),
            Field("install_date", "Install date", "date"),
            Field("warranty_expires", "Warranty expires", "date"),
            Field("certificate_expires", "Certificate expires", "date"),
            Field("inspection_due", "Next inspection due", "date"),
            Field("expected_life_years", "Expected life (years)", "number"),
            Field("age_years", "Age (years)", "number"),
            Field("open_work_orders", "Open work orders", "number"),
            Field("active", "Active", "yes_no"),
        ],
    },
    "pm_compliance": {
        "label": "PM compliance",
        "fields": [
            Field("schedule", "Schedule", "text"),
            Field("asset", "Asset", "text"),
            Field("property", "Property", "text"),
            Field("interval", "Interval", "text"),
            Field("next_due_date", "Next due date", "date"),
            Field("last_generated", "Last generated", "date"),
            Field("generated", "Work orders generated", "number"),
            Field("completed_on_time", "Completed on time", "number"),
            Field("completed_late", "Completed late", "number"),
            Field("still_open", "Still open", "number"),
            Field("compliance_pct", "Compliance %", "number"),
        ],
    },
}


def field_map(source: str) -> dict[str, Field]:
    return {f.key: f for f in SOURCES[source]["fields"]}


def available_fields(source: str, user) -> tuple[dict[str, Field], set[str]]:
    """(fields the user may use, names that exist but are hidden from this user)."""
    allowed, hidden = {}, set()
    for f in SOURCES[source]["fields"]:
        if f.cost and not services.can_see_cost_fields(user):
            hidden.add(f.key)
        else:
            allowed[f.key] = f
    return allowed, hidden


def _names(session: Session, model, label) -> dict:
    return {row.id: label(row) for row in session.scalars(select(model))}


def _place_names(session: Session) -> dict:
    return {
        "property": _names(session, Property, lambda r: r.name),
        "building": _names(session, Building, lambda r: r.name),
        "floor": _names(session, Floor, lambda r: r.name),
        "unit": _names(session, Unit, lambda r: f"Unit {r.unit_number}"),
        "location": _names(session, Location, lambda r: r.name),
        "asset": _names(session, Asset, lambda r: r.name),
    }


def _cost_totals(session: Session) -> dict:
    """Per work order: labor, vendor, misc and parts totals. Callers only read the work orders they can see."""
    totals: dict[str, dict] = {}

    def slot(wo_id):
        return totals.setdefault(wo_id, {"labor": 0.0, "vendor": 0.0, "misc": 0.0, "parts": 0.0})

    for wo_id, amount in session.execute(select(TimeEntry.work_order_id, func.sum(TimeEntry.labor_cost))
                                         .group_by(TimeEntry.work_order_id)):
        slot(wo_id)["labor"] = float(amount or 0)
    for wo_id, kind, amount in session.execute(select(WorkOrderCost.work_order_id, WorkOrderCost.kind,
                                                      func.sum(WorkOrderCost.amount))
                                               .group_by(WorkOrderCost.work_order_id, WorkOrderCost.kind)):
        slot(wo_id)["vendor" if kind == "Vendor" else "misc"] += float(amount or 0)
    for wo_id, amount in session.execute(select(WorkOrderPart.work_order_id,
                                                func.sum(WorkOrderPart.quantity * WorkOrderPart.unit_cost))
                                         .group_by(WorkOrderPart.work_order_id)):
        slot(wo_id)["parts"] = float(amount or 0)
    return totals


def load_rows(session: Session, user, source: str, today: dt.date) -> list[dict]:
    """Every visible row of the source, as field values. Cost fields are only filled for people who can see them."""
    if source == "work_orders":
        return _work_order_rows(session, user, today)
    if source == "assets":
        return _asset_rows(session, user, today)
    if source == "pm_compliance":
        return _pm_rows(session, user)
    raise KeyError(source)


def _work_order_rows(session, user, today):
    places = _place_names(session)
    show_costs = services.can_see_cost_fields(user)
    costs = _cost_totals(session) if show_costs else {}
    orders = session.scalars(services.visible_work_orders(user).options(
        selectinload(WorkOrder.assets), selectinload(WorkOrder.classification))).all()
    rows = []
    for wo in orders:
        opened = wo.created_at.date() if wo.created_at else None
        completed = wo.completed_at.date() if wo.completed_at else None
        is_open = wo.status in OPEN_STATUSES
        if completed:
            end = completed
        elif is_open:
            end = today
        else:
            end = None
        row = {
            "number": wo.number,
            "title": wo.title,
            "status": wo.status,
            "priority": wo.priority,
            "property": places["property"].get(wo.property_id),
            "building": places["building"].get(wo.building_id),
            "floor": places["floor"].get(wo.floor_id),
            "unit": places["unit"].get(wo.unit_id),
            "location": places["location"].get(wo.location_id),
            "asset": ", ".join(a.name for a in wo.assets) or None,
            "classification": wo.classification.value if wo.classification else None,
            "opened_date": opened,
            "due_date": wo.due_date,
            "completed_date": completed,
            "days_open": (end - opened).days if end and opened else None,
            "days_to_complete": (completed - opened).days if completed and opened else None,
            "is_overdue": bool(is_open and wo.due_date and wo.due_date < today),
            "is_on_time": (completed <= wo.due_date if (completed and wo.due_date) else (True if completed else None)),
        }
        if show_costs:
            c = costs.get(wo.id, {"labor": 0.0, "vendor": 0.0, "misc": 0.0, "parts": 0.0})
            row.update({
                "labor_cost": round(c["labor"], 2), "vendor_cost": round(c["vendor"], 2),
                "misc_cost": round(c["misc"], 2), "parts_cost": round(c["parts"], 2),
                "total_cost": round(c["labor"] + c["vendor"] + c["misc"] + c["parts"], 2),
            })
        rows.append(row)
    return rows


def _asset_rows(session, user, today):
    places = _place_names(session)
    prop_ids = services.visible_property_ids(user)
    q = select(Asset)
    if prop_ids is not None:
        q = q.where(Asset.property_id.in_(prop_ids or [""]))
    assets = session.scalars(q).all()
    open_ids = services.visible_work_orders(user).where(
        WorkOrder.status.in_(OPEN_STATUSES)).with_only_columns(WorkOrder.id)
    open_counts: dict[str, int] = {}
    for asset_id, n in session.execute(select(work_order_assets.c.asset_id, func.count())
                                       .where(work_order_assets.c.work_order_id.in_(open_ids))
                                       .group_by(work_order_assets.c.asset_id)):
        open_counts[asset_id] = n
    rows = []
    for a in assets:
        age = round((today - a.install_date).days / 365.25, 1) if a.install_date else None
        rows.append({
            "name": a.name,
            "asset_type": a.asset_type.value if a.asset_type else None,
            "make": a.make, "model": a.model, "serial_number": a.serial_number,
            "property": places["property"].get(a.property_id),
            "building": places["building"].get(a.building_id),
            "floor": places["floor"].get(a.floor_id),
            "unit": places["unit"].get(a.unit_id),
            "location": places["location"].get(a.location_id),
            "install_date": a.install_date,
            "warranty_expires": a.warranty_expires,
            "certificate_expires": a.certificate_expires,
            "inspection_due": a.inspection_due,
            "expected_life_years": a.expected_life_years,
            "age_years": age,
            "open_work_orders": open_counts.get(a.id, 0),
            "active": bool(a.active),
        })
    return rows


def _pm_rows(session, user):
    prop_ids = services.visible_property_ids(user)
    q = select(PMSchedule).options(selectinload(PMSchedule.assets))
    if prop_ids is not None:
        q = q.where(PMSchedule.property_id.in_(prop_ids or [""]))
    schedules = session.scalars(q).all()
    places = _place_names(session)
    by_schedule: dict[str, list[WorkOrder]] = {}
    for wo in session.scalars(services.visible_work_orders(user).where(WorkOrder.source_pm_schedule_id.isnot(None))):
        by_schedule.setdefault(wo.source_pm_schedule_id, []).append(wo)
    rows = []
    for s in schedules:
        orders = by_schedule.get(s.id, [])
        on_time = sum(1 for w in orders if w.status == "Completed" and w.completed_at
                      and (not w.due_date or w.completed_at.date() <= w.due_date))
        late = sum(1 for w in orders if w.status == "Completed" and w.completed_at
                   and w.due_date and w.completed_at.date() > w.due_date)
        still_open = sum(1 for w in orders if w.status in OPEN_STATUSES)
        completed = on_time + late
        assets = ", ".join(a.name for a in s.assets) or (s.asset.name if s.asset else None)
        rows.append({
            "schedule": s.name,
            "asset": assets,
            "property": places["property"].get(s.property_id),
            "interval": f"Every {s.interval_count} {s.interval_unit}",
            "next_due_date": s.next_due_date,
            "last_generated": s.last_generated_at.date() if s.last_generated_at else None,
            "generated": len(orders),
            "completed_on_time": on_time,
            "completed_late": late,
            "still_open": still_open,
            "compliance_pct": round(100 * on_time / completed, 1) if completed else None,
        })
    return rows
