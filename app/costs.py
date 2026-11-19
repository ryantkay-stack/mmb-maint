"""Costing: reporting periods, and cost totals rolled up the location hierarchy.

Labor cost comes from time entries (hours x the rate in force when logged).
Vendor and miscellaneous costs come from work order cost lines. Both are dated
(work date or cost date), so any period can be totalled. Totals for a location
include every work order at or below it, because each work order carries its
full chain of property, building, floor, unit, room and asset.
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import services
from .models import TimeEntry, User, WorkOrder, WorkOrderAssignment, WorkOrderCost, WorkOrderPart

PERIOD_CHOICES = [
    ("last_month", "Last month"),
    ("last_year", "Last year"),
    ("ytd", "Year to date"),
    ("range", "Date range"),
    ("all", "All time"),
]
DEFAULT_PERIOD = "ytd"
ROLLUP_COLUMNS = ("property_id", "building_id", "floor_id", "unit_id", "location_id", "asset_id")


def local_bounds_utc(start: dt.date, end: dt.date) -> tuple[dt.datetime, dt.datetime]:
    """UTC timestamps (naive, as stored) for the start of `start` and the end of `end` in the building's time zone."""
    from .scheduler import pm_timezone
    tz = pm_timezone()
    lo = dt.datetime.combine(start, dt.time.min, tzinfo=tz).astimezone(dt.timezone.utc).replace(tzinfo=None)
    hi = dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min, tzinfo=tz).astimezone(dt.timezone.utc).replace(tzinfo=None)
    return lo, hi


def _parse_date(text: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat((text or "").strip())
    except ValueError:
        return None


def period_bounds(period: str, today: dt.date, date_from: dt.date | None = None,
                  date_to: dt.date | None = None) -> tuple[dt.date, dt.date, str]:
    """(start, end, label) for a period. Unknown choices fall back to year to date."""
    if period == "last_month":
        end = today.replace(day=1) - dt.timedelta(days=1)
        start = end.replace(day=1)
        return start, end, f"Last month ({start:%B %Y})"
    if period == "last_year":
        year = today.year - 1
        return dt.date(year, 1, 1), dt.date(year, 12, 31), f"Last year ({year})"
    if period == "range" and date_from and date_to:
        start, end = sorted([date_from, date_to])
        return start, end, f"{start:%b %d, %Y} to {end:%b %d, %Y}"
    if period == "all":
        return dt.date(2000, 1, 1), dt.date(2100, 12, 31), "All time"
    return dt.date(today.year, 1, 1), today, f"Year to date ({today.year})"


@dataclass
class PeriodChoice:
    period: str
    start: dt.date
    end: dt.date
    label: str
    from_value: str
    to_value: str


def period_from_args(args, today: dt.date | None = None) -> PeriodChoice:
    """Reads ?period=, ?from= and ?to= from the request."""
    today = today or dt.date.today()
    period = args.get("period") or DEFAULT_PERIOD
    if period not in dict(PERIOD_CHOICES):
        period = DEFAULT_PERIOD
    date_from = _parse_date(args.get("from"))
    date_to = _parse_date(args.get("to"))
    start, end, label = period_bounds(period, today, date_from, date_to)
    return PeriodChoice(
        period=period, start=start, end=end, label=label,
        from_value=(date_from or start).isoformat(), to_value=(date_to or end).isoformat(),
    )


def vendor_work_order_ids(vendor_id: str):
    """Work orders a vendor has invoiced or been assigned to, current or past."""
    invoiced = select(WorkOrderCost.work_order_id).where(WorkOrderCost.vendor_id == vendor_id)
    assigned = select(WorkOrderAssignment.work_order_id).where(WorkOrderAssignment.vendor_id == vendor_id)
    return invoiced.union(assigned)


def person_work_order_ids(user_id: str):
    return select(TimeEntry.work_order_id).where(TimeEntry.user_id == user_id)


def scope_work_orders(session: Session, user: User, *, level: str | None = None,
                      record_id: str | None = None, property_id: str | None = None,
                      vendor_id: str | None = None, person_id: str | None = None) -> list[WorkOrder]:
    """Work orders the user may see, limited to one place in the hierarchy or to one vendor/person.

    level is one of property, building, floor, unit, location or asset.
    """
    q = services.visible_work_orders(user, property_id)
    if level and record_id:
        q = q.where(getattr(WorkOrder, f"{level}_id") == record_id)
    if vendor_id:
        q = q.where(WorkOrder.id.in_(vendor_work_order_ids(vendor_id)))
    if person_id:
        q = q.where(WorkOrder.id.in_(person_work_order_ids(person_id)))
    return list(session.scalars(q.order_by(WorkOrder.created_at.desc())))


@dataclass
class CostReport:
    label: str
    start: dt.date
    end: dt.date
    work_orders: int = 0
    hours: float = 0.0
    unrated_hours: float = 0.0
    labor: float = 0.0
    vendor: float = 0.0
    misc: float = 0.0
    people: list = field(default_factory=list)
    vendors: list = field(default_factory=list)
    months: list = field(default_factory=list)
    _per_wo: dict = field(default_factory=dict)
    _wo_cols: dict = field(default_factory=dict)

    parts: float = 0.0

    @property
    def total(self) -> float:
        return self.labor + self.vendor + self.misc + self.parts

    def cost_by(self, column: str) -> dict[str, float]:
        """Totals keyed by one hierarchy column, e.g. unit_id. Used to roll costs into the rows below a place."""
        out: dict[str, float] = defaultdict(float)
        for wo_id, amounts in self._per_wo.items():
            key = self._wo_cols.get(wo_id, {}).get(column)
            if key:
                out[key] += sum(amounts)
        return dict(out)


def cost_report(session: Session, work_orders: list[WorkOrder], choice: PeriodChoice) -> CostReport:
    report = CostReport(label=choice.label, start=choice.start, end=choice.end, work_orders=len(work_orders))
    report._wo_cols = {w.id: {c: getattr(w, c) for c in ROLLUP_COLUMNS} for w in work_orders}
    report._per_wo = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
    wo_ids = [w.id for w in work_orders]
    if not wo_ids:
        return report

    people: dict[str, dict] = {}
    vendors: dict[str, dict] = {}
    months: dict[tuple[int, int], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])

    entries = session.scalars(select(TimeEntry).where(
        TimeEntry.work_order_id.in_(wo_ids),
        TimeEntry.work_date >= choice.start, TimeEntry.work_date <= choice.end)).all()
    for e in entries:
        cost = e.labor_cost or 0.0
        hours = e.minutes / 60
        unrated = not e.hourly_rate
        report.labor += cost
        report.hours += hours
        if unrated:
            report.unrated_hours += hours
        report._per_wo[e.work_order_id][0] += cost
        months[(e.work_date.year, e.work_date.month)][0] += cost
        person = people.setdefault(e.user_id, {
            "user_id": e.user_id, "name": e.user.display_name if e.user else "",
            "hours": 0.0, "cost": 0.0, "unrated": False})
        person["hours"] += hours
        person["cost"] += cost
        person["unrated"] = person["unrated"] or unrated

    costs = session.scalars(select(WorkOrderCost).where(
        WorkOrderCost.work_order_id.in_(wo_ids),
        WorkOrderCost.cost_date >= choice.start, WorkOrderCost.cost_date <= choice.end)).all()
    for c in costs:
        if c.kind == "Vendor":
            report.vendor += c.amount
            report._per_wo[c.work_order_id][1] += c.amount
            months[(c.cost_date.year, c.cost_date.month)][1] += c.amount
            row = vendors.setdefault(c.vendor_id, {
                "vendor_id": c.vendor_id, "name": c.vendor.company_name if c.vendor else "",
                "cost": 0.0, "lines": 0})
            row["cost"] += c.amount
            row["lines"] += 1
        else:
            report.misc += c.amount
            report._per_wo[c.work_order_id][2] += c.amount
            months[(c.cost_date.year, c.cost_date.month)][2] += c.amount

    lo, hi = local_bounds_utc(choice.start, choice.end)
    parts = session.scalars(select(WorkOrderPart).where(
        WorkOrderPart.work_order_id.in_(wo_ids),
        WorkOrderPart.created_at >= lo, WorkOrderPart.created_at < hi)).all()
    for part in parts:
        report.parts += part.total
        report._per_wo[part.work_order_id][3] += part.total
        months[(part.created_at.year, part.created_at.month)][3] += part.total

    report.people = sorted(people.values(), key=lambda p: -p["cost"])
    report.vendors = sorted(vendors.values(), key=lambda v: -v["cost"])
    report.months = [
        {"label": f"{y}-{m:02d}", "labor": lab, "vendor": ven, "misc": misc, "parts": prt,
         "total": lab + ven + misc + prt}
        for (y, m), (lab, ven, misc, prt) in sorted(months.items())
    ]
    return report
