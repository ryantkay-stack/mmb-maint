"""Multi-property foundation: sign-in, per-property roles, isolation, numbering, codes, migrations."""
import datetime as dt

import pytest
from sqlalchemy import insert, select, update

from app import services
from app.migrations import MIGRATIONS, make_code, run as run_migrations
from app.models import (
    Building, Floor, ChangeHistory, Portfolio, Property, Unit, User, Vendor, WorkOrder, WorkOrderCost,
    TimeEntry, user_properties,
)
from tests.test_routes import login_as
from tests.test_costs import choice


def second_property(db, code="OAK", name="Oak Court"):
    """A second property with one building, floor and unit, so it can hold work orders."""
    prop = Property(name=name, address="10 Oak Ave", code=code, active=True)
    db.add(prop)
    db.flush()
    building = Building(property_id=prop.id, name="Main building")
    db.add(building)
    db.flush()
    floor = Floor(property_id=prop.id, building_id=building.id, name="Floor 1", level=1)
    db.add(floor)
    db.flush()
    unit = Unit(property_id=prop.id, building_id=building.id, floor_id=floor.id, unit_number="201",
                occupancy_status="Leased")
    db.add(unit)
    db.commit()
    return prop, unit


def make_wo_at(db, actor, unit):
    data = {"property_id": unit.property_id, "unit_id": unit.id,
            "classification_id": services.get_lookup(db, "classification", "Corrective").id,
            "priority": "Normal", "title": f"Work at {unit.unit_number}", "assignments": []}
    wo = services.create_work_order(db, data, actor)
    db.commit()
    return wo


def ranstead(db):
    return db.scalars(select(Property).where(Property.code == "RANS")).one()


def set_membership(db, user, prop, role):
    db.execute(update(user_properties).where(user_properties.c.user_id == user.id,
                                             user_properties.c.property_id == prop.id).values(role=role))
    db.commit()


def test_pages_need_sign_in_but_the_request_form_does_not(app):
    client = app.test_client()
    assert client.get("/").status_code == 302
    assert "/login" in client.get("/").headers["Location"]
    assert client.get("/request").status_code == 200


def test_sign_in_with_password_and_wrong_password(app, db, people):
    services.set_sign_in(people["admin"], "siteadmin", "correct horse")
    db.commit()
    client = app.test_client()
    bad = client.post("/login", data={"login_name": "siteadmin", "password": "nope"})
    assert bad.status_code == 200 and b"match" in bad.data
    good = client.post("/login", data={"login_name": "siteadmin", "password": "correct horse"})
    assert good.status_code == 302
    assert client.get("/").status_code == 200
    client.post("/logout")
    assert client.get("/").status_code == 302


def test_first_sign_in_setup_is_only_from_this_computer(app, db, people):
    client = app.test_client()
    assert client.get("/login", environ_overrides={"REMOTE_ADDR": "10.0.0.25"}).status_code == 403
    local = app.test_client()
    assert b"Set up sign-in" in local.get("/login").data
    response = local.post("/login", data={"user_id": people["manager"].id, "login_name": "pm",
                                          "password": "long enough", "confirm": "long enough"})
    assert response.status_code == 302
    db.expire_all()
    assert db.get(User, people["manager"].id).login_name == "pm"
    assert b"Sign in" in local.get("/login").data and b"Set up" not in local.get("/login").data


def test_weak_password_is_refused(db, people):
    with pytest.raises(ValueError):
        services.set_sign_in(people["admin"], "siteadmin", "short")


def test_dev_switcher_is_off_unless_enabled(app, people):
    app.config["DEV_SWITCHER"] = False
    client = app.test_client()
    assert client.post("/act-as", data={"user_id": people["admin"].id}).status_code == 404


def test_role_at_a_property_narrows_access(app, db, people):
    oak, _ = second_property(db)
    manager = people["manager"]
    manager.properties.append(oak)
    db.commit()
    set_membership(db, manager, oak, "Viewer")
    assert services.effective_role(db, manager, oak.id) == "Viewer"
    assert services.can_manage_property(db, manager, oak.id) is False
    assert services.can_manage_property(db, manager, ranstead(db).id) is True  # Manager at Ranstead by default
    set_membership(db, manager, oak, None)
    assert services.effective_role(db, manager, oak.id) == "Manager"
    assert services.can_manage_property(db, manager, oak.id) is True


def test_a_viewer_at_one_property_cannot_accept_requests_there(app, db, people, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    from app.models import ServiceRequest
    from tests.test_requests import _public_post, _unit_one
    client = app.test_client()
    _public_post(client, f"unit:{_unit_one(db).id}", requester_email="role@example.com")
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "role@example.com")).one()
    manager = people["manager"]
    set_membership(db, manager, ranstead(db), "Viewer")
    login_as(client, manager)
    response = client.post(f"/requests/{req.id}/accept", data={"classification_id": "x"})
    assert response.status_code == 403


def test_user_sees_only_their_properties(app, db, people):
    oak, oak_unit = second_property(db)
    wo = make_wo_at(db, people["admin"], oak_unit)
    client = app.test_client()
    login_as(client, people["maint"])  # assigned to Ranstead only
    assert client.get(f"/work-orders/{wo.id}").status_code == 404
    assert oak.name not in client.get("/hierarchy").get_data(as_text=True)


def test_each_property_numbers_its_own_work_orders(db, people):
    oak, oak_unit = second_property(db)
    rans_unit = db.scalars(select(Unit).where(Unit.property_id == ranstead(db).id)).first()
    a = make_wo_at(db, people["admin"], oak_unit)
    b = make_wo_at(db, people["admin"], rans_unit)
    c = make_wo_at(db, people["admin"], oak_unit)
    assert a.number == "OAK-WO-000001" and c.number == "OAK-WO-000002"
    assert b.number == "RANS-WO-000001" or b.number.startswith("RANS-WO-")


def test_child_records_and_history_carry_the_property(db, people):
    oak, oak_unit = second_property(db)
    wo = make_wo_at(db, people["admin"], oak_unit)
    cost = services.add_work_order_cost(db, wo, people["admin"], "Misc", "12", "Filter", dt.date.today())
    services.add_work_order_part(db, wo, people["admin"], "Belt", "1", "9")
    db.commit()
    assert cost.property_id == oak.id
    history = db.scalars(select(ChangeHistory).where(ChangeHistory.record_id == wo.id)).first()
    assert history is not None and history.property_id == oak.id
    assert db.scalars(select(WorkOrderCost.property_id).where(WorkOrderCost.id == cost.id)).one() == oak.id


def test_property_codes_are_short_unique_and_made_from_the_name(db):
    assert services.property_code_for(db, "", "Oak Court") == "OAK"
    assert services.property_code_for(db, "blf", "Other") == "BLF"  # a free code is used, in capitals
    assert make_code("The Ranstead", set()) == "RANS"
    assert make_code("Oak Court", {"OAK"}) == "OAK2"
    assert make_code("Oak Court", set()) == "OAK"
    with pytest.raises(ValueError):
        services.property_code_for(db, "waytoolongcode", "Name")
    with pytest.raises(ValueError):
        services.property_code_for(db, "RANS", "Another")  # already used by The Ranstead


def test_property_request_form_lists_only_that_property(app, db):
    second_property(db)
    client = app.test_client()
    oak_page = client.get("/request/OAK").get_data(as_text=True)
    assert "Requests for Oak Court" in oak_page
    assert "The Ranstead" not in oak_page
    assert client.get("/request/NOPE").status_code == 404


def test_request_form_refuses_a_place_from_another_property(app, db, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    from tests.test_requests import _public_post
    second_property(db)
    ran_unit = db.scalars(select(Unit).where(Unit.property_id == ranstead(db).id, Unit.unit_number == "201")).one()
    response = _public_post(app.test_client(), f"unit:{ran_unit.id}", property_code="OAK",
                            requester_email="wrongplace@example.com")
    assert response.status_code == 400


def test_vendor_can_be_linked_to_properties(app, db, people):
    oak, _ = second_property(db)
    login_as(app.test_client(), people["manager"])
    client = app.test_client()
    login_as(client, people["admin"])
    client.post("/vendors", data={"company_name": "Linked Co", "property_ids": [oak.id]})
    vendor = db.scalars(select(Vendor).where(Vendor.company_name == "Linked Co")).one()
    db.refresh(vendor)
    assert [p.code for p in vendor.properties] == ["OAK"]


def test_business_unit_can_be_created_and_assigned(app, db, people):
    client = app.test_client()
    login_as(client, people["admin"])
    client.post("/business-units", data={"name": "Residential"})
    unit = db.scalars(select(Portfolio).where(Portfolio.name == "Residential")).one()
    client.post("/business-units/assign", data={"property_id": ranstead(db).id, "portfolio_id": unit.id})
    db.expire_all()
    assert ranstead(db).portfolio_id == unit.id
    assert client.get("/business-units").status_code == 200


def test_migrations_run_once_and_fill_in_codes(app, db):
    engine = app.extensions["engine"]
    assert run_migrations(engine) == []  # already recorded as run
    # Put the database back to the state before migration 1 and check it fills the gaps.
    from sqlalchemy import text
    with engine.begin() as conn:
        conn.execute(text("UPDATE properties SET code = NULL"))
        conn.execute(text("DELETE FROM schema_version WHERE version = 1"))
    assert run_migrations(engine) == ["1: Multi-property foundation: property codes, property links on records, document and history links"]
    db.expire_all()
    assert ranstead(db).code == "RANS"
    assert run_migrations(engine) == []


def test_migration_list_is_numbered_and_unique():
    numbers = [m[0] for m in MIGRATIONS]
    assert len(numbers) == len(set(numbers))
    assert numbers == sorted(numbers)


def test_users_screen_saves_property_roles_and_sign_in(app, db, people):
    oak, _ = second_property(db)
    client = app.test_client()
    login_as(client, people["admin"])
    ranstead_id = ranstead(db).id
    response = client.post(f"/users/{people['hvac'].id}", data={
        "display_name": people["hvac"].display_name, "role": "Technician", "active": "on",
        "property_ids": [ranstead_id, oak.id],
        f"property_role_{oak.id}": "Viewer", f"property_role_{ranstead_id}": "",
        "login_name": "hvac", "password": "technician pass",
    })
    assert response.status_code == 302
    db.expire_all()
    hvac = db.get(User, people["hvac"].id)
    assert hvac.login_name == "hvac" and hvac.password_hash
    assert services.effective_role(db, hvac, oak.id) == "Viewer"
    assert services.effective_role(db, hvac, ranstead_id) == "Technician"
    assert services.authenticate(db, "hvac", "technician pass") is not None
