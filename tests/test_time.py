import datetime as dt

import pytest
from sqlalchemy import select

from app import services
from app.models import TimeEntry, Unit, WorkOrder


def make_work_order(db, actor):
    unit = db.scalars(select(Unit).order_by(Unit.unit_number)).first()
    data = {
        "property_id": unit.property_id, "unit_id": unit.id,
        "classification_id": services.get_lookup(db, "classification", "Corrective").id,
        "priority": "Normal", "title": "Timer test", "assignments": [],
    }
    wo = services.create_work_order(db, data, actor)
    db.commit()
    return wo


def test_decimal_hours_convert_to_minutes():
    assert services.hours_to_minutes("0.25") == 15
    assert services.hours_to_minutes("1.5") == 90
    assert services.hours_to_minutes("2") == 120
    for bad in ["", "abc", "0", "25", "-1"]:
        with pytest.raises(ValueError):
            services.hours_to_minutes(bad)


def test_start_then_end_calculates_minutes(db, people):
    wo = make_work_order(db, people["admin"])
    start = dt.datetime(2026, 10, 19, 8, 0)
    entry = services.start_timer(db, wo, people["admin"], now=start)
    db.commit()
    assert entry.running and entry.minutes == 0
    services.stop_timer(db, wo, people["admin"], now=start + dt.timedelta(minutes=47))
    db.commit()
    db.refresh(entry)
    assert entry.minutes == 47
    assert not entry.running
    assert entry.hours == 0.78


def test_only_one_timer_at_a_time_per_person(db, people):
    wo = make_work_order(db, people["admin"])
    services.start_timer(db, wo, people["admin"], now=dt.datetime(2026, 10, 19, 8, 0))
    db.commit()
    with pytest.raises(ValueError):
        services.start_timer(db, wo, people["admin"], now=dt.datetime(2026, 10, 19, 9, 0))


def test_several_entries_on_one_work_order(db, people):
    wo = make_work_order(db, people["admin"])
    for hour in (8, 13):
        services.start_timer(db, wo, people["admin"], now=dt.datetime(2026, 10, 19, hour, 0))
        services.stop_timer(db, wo, people["admin"], now=dt.datetime(2026, 10, 19, hour, 30))
        db.commit()
    db.expire_all()
    entries = db.scalars(select(TimeEntry).where(TimeEntry.work_order_id == wo.id)).all()
    assert len(entries) == 2
    assert sum(e.minutes for e in entries) == 60


def test_stop_without_a_running_timer_is_refused(db, people):
    wo = make_work_order(db, people["admin"])
    with pytest.raises(ValueError):
        services.stop_timer(db, wo, people["admin"])


def test_routes_start_end_and_typed_decimal_entry(app, db, people):
    wo = make_work_order(db, people["admin"])
    client = app.test_client()
    client.post("/act-as", data={"user_id": people["admin"].id})

    page = client.get(f"/work-orders/{wo.id}").get_data(as_text=True)
    assert 'class="timer-start"' in page and 'class="timer-end"' not in page

    client.post(f"/work-orders/{wo.id}/timer/start")
    page = client.get(f"/work-orders/{wo.id}").get_data(as_text=True)
    assert 'class="timer-end"' in page and 'class="timer-start"' not in page

    client.post(f"/work-orders/{wo.id}/timer/stop")
    client.post(f"/work-orders/{wo.id}/time", data={"hours": "0.25", "work_date": "2026-10-19"})
    db.expire_all()
    minutes = sorted(e.minutes for e in db.scalars(select(TimeEntry).where(TimeEntry.work_order_id == wo.id)))
    assert 15 in minutes
    assert len(minutes) == 2
    assert all(m >= 1 for m in minutes)
