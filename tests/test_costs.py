import datetime as dt

import pytest
from sqlalchemy import select

from app import costs, services
from app.models import TimeEntry, Unit, Vendor, WorkOrder


def a_vendor(db):
    vendor = db.scalars(select(Vendor)).first()
    if vendor is None:
        vendor = Vendor(company_name="Test Cooling Co", status="Active")
        db.add(vendor)
        db.commit()
    return vendor


def first_unit(db):
    return db.scalars(select(Unit).order_by(Unit.unit_number)).first()


def make_wo(db, actor, unit):
    data = {
        "property_id": unit.property_id, "unit_id": unit.id,
        "classification_id": services.get_lookup(db, "classification", "Corrective").id,
        "priority": "Normal", "title": "Costing test", "assignments": [],
    }
    wo = services.create_work_order(db, data, actor)
    db.commit()
    return wo


def choice(start, end, period="range"):
    return costs.PeriodChoice(period=period, start=start, end=end, label="t",
                              from_value=start.isoformat(), to_value=end.isoformat())


def test_labor_is_priced_at_the_rate_in_force_when_logged(db, people):
    tech = people["hvac"]
    tech.hourly_rate = 40.0
    db.commit()
    wo = make_wo(db, people["admin"], first_unit(db))
    entry = services.add_time_entry(db, wo, tech, dt.date(2026, 10, 1), 30, None)
    db.commit()
    assert entry.labor_cost == 20.0
    tech.hourly_rate = 60.0
    db.commit()
    db.refresh(entry)
    assert entry.labor_cost == 20.0, "a later rate change must not rewrite history"


def test_person_without_a_rate_costs_zero_and_is_flagged(db, people):
    tech = people["maint"]
    tech.hourly_rate = None
    db.commit()
    wo = make_wo(db, people["admin"], first_unit(db))
    services.add_time_entry(db, wo, tech, dt.date(2026, 10, 1), 60, None)
    db.commit()
    report = costs.cost_report(db, [wo], choice(dt.date(2026, 10, 1), dt.date(2026, 10, 31)))
    assert report.labor == 0
    assert report.unrated_hours == 1.0
    assert report.people[0]["unrated"] is True


def test_vendor_and_misc_costs_need_the_right_details(db, people):
    wo = make_wo(db, people["admin"], first_unit(db))
    vendor = a_vendor(db)
    services.add_work_order_cost(db, wo, people["admin"], "Vendor", "125.50", "Compressor", dt.date(2026, 10, 2),
                                 vendor_id=vendor.id)
    services.add_work_order_cost(db, wo, people["admin"], "Misc", "12", "Filter", dt.date(2026, 10, 2))
    db.commit()
    with pytest.raises(ValueError):
        services.add_work_order_cost(db, wo, people["admin"], "Vendor", "10", "No vendor", dt.date(2026, 10, 2))
    with pytest.raises(ValueError):
        services.add_work_order_cost(db, wo, people["admin"], "Misc", "0", "Zero", dt.date(2026, 10, 2))
    with pytest.raises(ValueError):
        services.add_work_order_cost(db, wo, people["admin"], "Misc", "5", "  ", dt.date(2026, 10, 2))


def test_costs_roll_up_through_every_level_of_the_hierarchy(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit)
    services.add_time_entry(db, wo, people["hvac"], dt.date(2026, 10, 1), 60, None)
    services.add_work_order_cost(db, wo, people["admin"], "Misc", "10", "Parts", dt.date(2026, 10, 1))
    db.commit()
    db.refresh(wo)
    report = costs.cost_report(db, [wo], choice(dt.date(2026, 10, 1), dt.date(2026, 10, 31)))
    assert report.total == pytest.approx(report.labor + 10)
    assert report.cost_by("unit_id")[unit.id] == pytest.approx(report.total)
    assert report.cost_by("floor_id")[unit.floor_id] == pytest.approx(report.total)
    assert report.cost_by("building_id")[unit.building_id] == pytest.approx(report.total)
    assert report.cost_by("property_id")[unit.property_id] == pytest.approx(report.total)


def test_period_bounds():
    today = dt.date(2026, 10, 19)
    assert costs.period_bounds("last_month", today)[:2] == (dt.date(2026, 9, 1), dt.date(2026, 9, 30))
    assert costs.period_bounds("last_year", today)[:2] == (dt.date(2025, 1, 1), dt.date(2025, 12, 31))
    assert costs.period_bounds("ytd", today)[:2] == (dt.date(2026, 1, 1), today)
    start, end, _ = costs.period_bounds("range", today, dt.date(2026, 5, 9), dt.date(2026, 2, 1))
    assert (start, end) == (dt.date(2026, 2, 1), dt.date(2026, 5, 9)), "range is put in order"
    assert costs.period_bounds("nonsense", today)[0] == dt.date(2026, 1, 1)


def test_monthly_snapshots_split_costs_by_month(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit)
    services.add_work_order_cost(db, wo, people["admin"], "Misc", "10", "Sep part", dt.date(2026, 9, 3))
    services.add_work_order_cost(db, wo, people["admin"], "Misc", "30", "Oct part", dt.date(2026, 10, 3))
    db.commit()
    report = costs.cost_report(db, [wo], choice(dt.date(2026, 9, 1), dt.date(2026, 10, 31)))
    assert [(m["label"], m["total"]) for m in report.months] == [("2026-09", 10), ("2026-10", 30)]


def test_vendor_history_and_costs(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit)
    vendor = a_vendor(db)
    services.add_work_order_cost(db, wo, people["admin"], "Vendor", "200", "Repair", dt.date(2026, 10, 4),
                                 vendor_id=vendor.id)
    db.commit()
    orders = costs.scope_work_orders(db, people["admin"], vendor_id=vendor.id)
    assert [w.id for w in orders] == [wo.id]
    report = costs.cost_report(db, orders, choice(dt.date(2026, 10, 1), dt.date(2026, 10, 31)))
    assert report.vendor == 200 and report.vendors[0]["cost"] == 200


def test_costs_are_for_managers_and_rates_for_administrators(app, db, people):
    wo = make_wo(db, people["admin"], first_unit(db))
    client = app.test_client()
    client.post("/act-as", data={"user_id": people["hvac"].id})
    assert client.get("/costs").status_code == 403
    assert 'id="costs"' not in client.get(f"/work-orders/{wo.id}").get_data(as_text=True)
    client.post("/act-as", data={"user_id": people["admin"].id})
    assert client.get("/costs").status_code == 200
    assert 'id="costs"' in client.get(f"/work-orders/{wo.id}").get_data(as_text=True)


def test_admin_sets_hourly_rate_and_manager_cannot(app, db, people):
    client = app.test_client()
    client.post("/act-as", data={"user_id": people["admin"].id})
    client.post(f"/users/{people['hvac'].id}", data={"role": "Technician", "hourly_rate": "42.5", "active": "on"})
    db.expire_all()
    assert db.get(type(people["hvac"]), people["hvac"].id).hourly_rate == 42.5
    client.post("/act-as", data={"user_id": people["manager"].id})
    assert client.post(f"/users/{people['hvac'].id}", data={"role": "Technician", "hourly_rate": "1"}).status_code == 403


def test_work_order_cost_routes_add_and_remove(app, db, people):
    wo = make_wo(db, people["admin"], first_unit(db))
    client = app.test_client()
    client.post("/act-as", data={"user_id": people["admin"].id})
    client.post(f"/work-orders/{wo.id}/costs", data={"kind": "Misc", "amount": "9.99", "description": "Fuse",
                                                       "cost_date": "2026-10-05"})
    db.expire_all()
    from app.models import WorkOrderCost
    cost = db.scalars(select(WorkOrderCost).where(WorkOrderCost.work_order_id == wo.id)).first()
    assert cost.amount == 9.99 and cost.kind == "Misc"
    client.post(f"/work-orders/{wo.id}/costs/{cost.id}/delete")
    db.expire_all()
    assert db.scalars(select(WorkOrderCost).where(WorkOrderCost.work_order_id == wo.id)).first() is None
