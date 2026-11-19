"""Several assets per PM schedule and work order, and assets shown under their place in the tree."""
import datetime as dt

from sqlalchemy import select, text

from app import services
from app.models import Asset, Location, PMSchedule, Unit, WorkOrder
from tests.test_multi_property import make_wo_at, ranstead, second_property
from tests.test_routes import login_as


def _unit(db, prop=None):
    prop = prop or ranstead(db)
    return db.scalars(select(Unit).where(Unit.property_id == prop.id)).first()


def _asset(db, name, prop=None, **place):
    prop = prop or ranstead(db)
    a = Asset(property_id=prop.id, asset_type_id=services.lookup_options(db, "asset_type")[0].id,
              name=name, active=True, **place)
    db.add(a)
    db.commit()
    return a


def _pm(db, prop=None, name="Replace HVAC filter"):
    prop = prop or ranstead(db)
    s = PMSchedule(property_id=prop.id, name=name, next_due_date=dt.date(2026, 11, 1),
                   interval_count=3, interval_unit="months", priority="Normal", active=True)
    db.add(s)
    db.commit()
    return s


def test_work_order_takes_several_assets(app, db, people):
    unit = _unit(db)
    pump = _asset(db, "Pump A")
    fan = _asset(db, "Fan B")
    data = {"property_id": unit.property_id, "unit_id": unit.id,
            "classification_id": services.get_lookup(db, "classification", "Corrective").id,
            "priority": "Normal", "title": "Two assets", "assignments": [],
            "asset_ids": [fan.id, pump.id]}
    wo = services.create_work_order(db, data, people["admin"])
    db.commit()
    assert [a.name for a in wo.assets] == ["Fan B", "Pump A"]  # sorted by name
    assert wo.asset_id == fan.id  # the first one is kept on the single asset column


def test_asset_from_another_property_is_refused(app, db, people):
    unit = _unit(db)
    other, _unit2 = second_property(db)
    foreign = _asset(db, "Elsewhere", prop=other)
    data = {"property_id": unit.property_id, "unit_id": unit.id,
            "classification_id": services.get_lookup(db, "classification", "Corrective").id,
            "priority": "Normal", "title": "Wrong property", "assignments": [], "asset_ids": [foreign.id]}
    try:
        services.create_work_order(db, data, people["admin"])
    except ValueError as exc:
        assert "same property" in str(exc)
    else:
        raise AssertionError("expected a refusal")
    db.rollback()


def test_editing_work_order_assets_on_the_form(app, db, people):
    unit = _unit(db)
    a = _asset(db, "Boiler")
    b = _asset(db, "Chiller")
    wo = make_wo_at(db, people["admin"], unit)
    client = app.test_client()
    login_as(client, people["admin"])
    client.post(f"/work-orders/{wo.id}/edit", data={
        "title": wo.title, "priority": "Normal", "asset_ids": [a.id, b.id], "reason": "",
    })
    db.expire_all()
    wo = db.get(WorkOrder, wo.id)
    assert {x.id for x in wo.assets} == {a.id, b.id}
    assert wo.asset_id in (a.id, b.id)

    client.post(f"/work-orders/{wo.id}/edit", data={"title": wo.title, "priority": "Normal", "asset_ids": [b.id]})
    db.expire_all()
    assert [x.id for x in db.get(WorkOrder, wo.id).assets] == [b.id]

    client.post(f"/work-orders/{wo.id}/edit", data={"title": wo.title, "priority": "Normal"})  # none ticked
    db.expire_all()
    assert db.get(WorkOrder, wo.id).assets == []


def test_pm_schedule_takes_several_assets_and_shows_them(app, db, people):
    a = _asset(db, "Pump A")
    b = _asset(db, "Fan B")
    s = _pm(db)
    client = app.test_client()
    login_as(client, people["manager"])
    client.post(f"/pm/{s.id}/update", data={
        "name": s.name, "interval_count": "3", "interval_unit": "months", "priority": "Normal",
        "asset_ids": [a.id, b.id], "active": "on",
    })
    db.expire_all()
    s = db.get(PMSchedule, s.id)
    assert {x.id for x in s.assets} == {a.id, b.id}
    page = client.get("/pm").get_data(as_text=True)
    assert "Pump A, Fan B" in page or "Fan B, Pump A" in page


def test_asset_page_lists_work_orders_and_schedules_it_is_on(app, db, people):
    unit = _unit(db)
    a = _asset(db, "Shared asset")
    other = _asset(db, "Other asset")
    wo = make_wo_at(db, people["admin"], unit)
    wo.assets = [other, a]  # the asset is second, so it is not the "first" asset
    s = _pm(db, name="Shared PM")
    s.assets = [other, a]
    db.commit()
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get(f"/assets/{a.id}").get_data(as_text=True)
    assert wo.number in page
    assert "Shared PM" in page


def test_tree_shows_assets_under_their_place(app, db, people):
    unit = _unit(db)
    room = db.scalars(select(Location).where(Location.unit_id == unit.id)).first()
    _asset(db, "Room compressor", location_id=room.id, unit_id=None) if room else None
    _asset(db, "Unit thermostat", unit_id=unit.id)
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/locations").get_data(as_text=True)
    assert "Unit thermostat" in page
    assert "leaf asset" in page
    if room:
        assert "Room compressor" in page


def test_tree_hides_assets_from_the_public_request_form(app, db, people):
    unit = _unit(db)
    _asset(db, "Secret boiler", unit_id=unit.id)
    page = app.test_client().get("/request").get_data(as_text=True)
    assert "Secret boiler" not in page


def test_migration_copies_existing_single_assets_into_link_tables(app, db, people):
    from app.migrations import _link_existing_assets

    unit = _unit(db)
    a = _asset(db, "Legacy asset")
    wo = make_wo_at(db, people["admin"], unit)
    wo.asset_id = a.id
    db.execute(text("DELETE FROM work_order_assets WHERE work_order_id = :w"), {"w": wo.id})
    db.commit()
    engine = db.get_bind()
    with engine.begin() as conn:
        _link_existing_assets(conn)
        _link_existing_assets(conn)  # running twice adds nothing new
    db.expire_all()
    assert [x.id for x in db.get(WorkOrder, wo.id).assets] == [a.id]
