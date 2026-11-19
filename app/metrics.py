"""Response-time measures on work orders.

- Time to acknowledge: from when a request was received to when it was accepted (requests that became work orders).
- Time to start: from work order creation to Start.
- Time to close: from work order creation to Complete.
- Repeat repair: a work order on the same unit, for the same asset (or the same classification when no asset),
  that follows an earlier work order from the last REPEAT_WINDOW_DAYS days.

Times are in hours. Figures are medians, so one slow job does not hide the rest.
"""
import datetime as dt
import statistics
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ServiceRequest, WorkOrder

REPEAT_WINDOW_DAYS = 30


def _hours(later: dt.datetime | None, earlier: dt.datetime | None) -> float | None:
    if later is None or earlier is None:
        return None
    return round((later - earlier).total_seconds() / 3600, 1)


def _median(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return round(statistics.median(values), 1) if values else None


def _technician(wo: WorkOrder) -> str:
    for a in wo.assignments:
        if a.assignee_type == "user" and a.user:
            return a.user.display_name
    for a in wo.assignments:
        if a.assignee_type == "workgroup" and a.workgroup:
            return a.workgroup.name
    return "Unassigned"


def _repeat_key(wo: WorkOrder):
    if not wo.unit_id:
        return None
    return (wo.unit_id, wo.asset_id or f"class:{wo.classification_id}")


def _summarize(rows: list[dict]) -> dict:
    return {
        "count": len(rows),
        "acknowledge": _median([r["acknowledge"] for r in rows]),
        "start": _median([r["start"] for r in rows]),
        "close": _median([r["close"] for r in rows]),
        "repeats": sum(1 for r in rows if r["repeat"]),
        "open": sum(1 for r in rows if r["closed_at"] is None),
    }


def response_report(session: Session, prop_ids: list[str] | None, start: dt.date, end: dt.date) -> dict:
    """Response times for work orders created in the period, for the properties the user can see."""
    from .costs import local_bounds_utc
    period_start, window_end = local_bounds_utc(start, end)
    window_start, _ = local_bounds_utc(start - dt.timedelta(days=REPEAT_WINDOW_DAYS), start)
    q = select(WorkOrder).where(WorkOrder.created_at >= window_start, WorkOrder.created_at < window_end,
                                WorkOrder.status != "Cancelled")
    if prop_ids is not None:
        q = q.where(WorkOrder.property_id.in_(prop_ids))
    wos = list(session.scalars(q.order_by(WorkOrder.created_at)))

    request_by_wo = {r.work_order_id: r for r in session.scalars(
        select(ServiceRequest).where(ServiceRequest.work_order_id.in_([w.id for w in wos])))} if wos else {}

    earlier: dict = defaultdict(list)
    for wo in wos:
        key = _repeat_key(wo)
        if key:
            earlier[key].append(wo)

    rows = []
    for wo in wos:
        if wo.created_at < period_start:
            continue
        req = request_by_wo.get(wo.id)
        key = _repeat_key(wo)
        repeat = bool(key) and any(
            other.id != wo.id and other.created_at < wo.created_at
            and (wo.created_at - other.created_at).days <= REPEAT_WINDOW_DAYS
            for other in earlier[key])
        rows.append({
            "number": wo.number, "wo_id": wo.id, "priority": wo.priority, "technician": _technician(wo),
            "acknowledge": _hours(req.decided_at, req.created_at) if req else None,
            "start": _hours(wo.started_at, wo.created_at),
            "close": _hours(wo.completed_at, wo.created_at),
            "closed_at": wo.completed_at, "repeat": repeat,
        })

    by_priority = defaultdict(list)
    by_technician = defaultdict(list)
    for r in rows:
        by_priority[r["priority"]].append(r)
        by_technician[r["technician"]].append(r)
    priority_order = {"Emergency": 0, "High": 1, "Normal": 2, "Low": 3}
    return {
        "overall": _summarize(rows),
        "by_priority": sorted(((k, _summarize(v)) for k, v in by_priority.items()),
                              key=lambda kv: priority_order.get(kv[0], 9)),
        "by_technician": sorted(((k, _summarize(v)) for k, v in by_technician.items()), key=lambda kv: kv[0]),
        "repeat_rows": [r for r in rows if r["repeat"]],
    }
