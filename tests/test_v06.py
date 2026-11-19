"""0.06 changes: unit sort key, review queue, emergency alert, response times, parts, tenant charges."""
import datetime as dt

import pytest
from sqlalchemy import select, update

from app import costs, services
from app.metrics import response_report
from app.models import ServiceRequest, Unit, WorkOrder, unit_sort_key
from tests.test_requests import _laundry, _public_post, _unit_one
from tests.test_routes import login_as
from tests.test_costs import choice, first_unit, make_wo


def test_numeric_sort_key_puts_201_before_1001(db):
    assert unit_sort_key("201") == 201
    assert unit_sort_key("1001") == 1001
    assert unit_sort_key("Studio") == 10**9
    numbers = [u.unit_number for u in db.scalars(select(Unit).order_by(Unit.sort_key, Unit.unit_number))]
    assert numbers.index("209") < numbers.index("1001")
    assert numbers[0] == "201"


def test_sort_key_follows_a_renumber(db, people):
    unit = _unit_one(db)
    unit.unit_number = "1234"
    db.commit()
    assert db.get(Unit, unit.id).sort_key == 1234


def test_backfill_fills_units_saved_before_the_key_existed(db):
    db.execute(update(Unit).values(sort_key=None))
    db.commit()
    filled = services.backfill_unit_sort_keys(db)
    assert filled > 0
    assert db.scalars(select(Unit).where(Unit.sort_key.is_(None))).first() is None


def test_request_from_unconfirmed_unit_is_held_for_review(app, db, people, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    _public_post(client, f"unit:{_unit_one(db).id}", requester_email="new@example.com")
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "new@example.com")).one()
    assert req.needs_review is True
    assert "No earlier accepted request" in req.review_reason

    login_as(client, people["manager"])
    queue = client.get("/requests?queue=review").get_data(as_text=True)
    assert req.number in queue


def test_accepted_earlier_request_clears_the_hold_for_that_requester(app, db, people, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    unit = _unit_one(db)
    _public_post(client, f"unit:{unit.id}", requester_email="known@example.com")
    first = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "known@example.com")).one()
    first.status = "Accepted"
    db.commit()
    _public_post(client, f"unit:{unit.id}", requester_email="Known@example.com", title="Second problem")
    second = db.scalars(select(ServiceRequest).where(ServiceRequest.title == "Second problem")).one()
    assert second.needs_review is False


def test_vacant_unit_is_held_even_for_a_known_requester(app, db, people, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    unit = _unit_one(db)
    unit.occupancy_status = "Vacant"
    db.commit()
    _public_post(app.test_client(), f"unit:{unit.id}", requester_email="vacant@example.com")
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "vacant@example.com")).one()
    assert req.needs_review is True
    assert "vacant" in req.review_reason


def test_common_area_request_is_not_held(app, db, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    _public_post(app.test_client(), f"location:{_laundry(db).id}", requester_email="common@example.com")
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "common@example.com")).one()
    assert req.needs_review is False


def test_emergency_request_alerts_on_call_and_is_listed_first(app, db, people, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path / "outbox"))
    monkeypatch.setenv("MMB_ONCALL_EMAIL", "oncall@example.com")
    client = app.test_client()
    unit = _unit_one(db)
    _public_post(client, f"unit:{unit.id}", requester_email="calm@example.com", title="Calm problem")
    _public_post(client, f"unit:{unit.id}", requester_email="fire@example.com", title="No heat",
                 urgency="Emergency")
    emergency = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "fire@example.com")).one()
    assert "sent" in emergency.alert_status or "saved" in emergency.alert_status
    alerts = list((tmp_path / "outbox").glob("*oncall_example_com.eml"))
    assert alerts, "the on-call alert should be written to the outbox"
    assert "EMERGENCY" in alerts[0].read_text(errors="ignore")

    login_as(client, people["manager"])
    calm = db.scalars(select(ServiceRequest).where(ServiceRequest.title == "Calm problem")).one()
    page = client.get("/requests?status=New").get_data(as_text=True)
    assert page.index(emergency.number) < page.index(calm.number)


def test_no_on_call_contact_is_reported_not_hidden(app, db, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    monkeypatch.delenv("MMB_ONCALL_EMAIL", raising=False)
    monkeypatch.delenv("MMB_ONCALL_TEXT_GATEWAY", raising=False)
    _public_post(app.test_client(), f"unit:{_unit_one(db).id}", requester_email="nocall@example.com",
                 urgency="Emergency")
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "nocall@example.com")).one()
    assert "not set up" in req.alert_status


def test_parts_roll_into_cost_report_and_work_order(app, db, people):
    wo = make_wo(db, people["admin"], first_unit(db))
    services.add_work_order_part(db, wo, people["admin"], "Capacitor", "2", "14.50")
    services.add_work_order_part(db, wo, people["admin"], "Belt", "1", "9")
    db.commit()
    today = dt.date.today()
    report = costs.cost_report(db, [wo], choice(today - dt.timedelta(days=1), today + dt.timedelta(days=1)))
    assert report.parts == pytest.approx(38.0)
    assert report.total == pytest.approx(38.0)
    assert report.cost_by("unit_id")[first_unit(db).id] == pytest.approx(38.0)


def test_part_needs_name_quantity_and_cost(db, people):
    wo = make_wo(db, people["admin"], first_unit(db))
    with pytest.raises(ValueError):
        services.add_work_order_part(db, wo, people["admin"], "", "1", "5")
    with pytest.raises(ValueError):
        services.add_work_order_part(db, wo, people["admin"], "Belt", "0", "5")
    with pytest.raises(ValueError):
        services.add_work_order_part(db, wo, people["admin"], "Belt", "1", "abc")


def test_tenant_charge_needs_a_party_and_moves_through_statuses(db, people):
    wo = make_wo(db, people["admin"], first_unit(db))
    with pytest.raises(ValueError):
        services.add_work_order_cost(db, wo, people["admin"], "Misc", "40", "Filter", dt.date.today(),
                                     chargeable=True, charge_to="")
    cost = services.add_work_order_cost(db, wo, people["admin"], "Misc", "40", "Filter", dt.date.today(),
                                        chargeable=True, charge_to="Unit 201 lease")
    assert cost.charge_status == "Not billed"
    services.set_charge_status(db, cost, people["admin"], "Billed")
    assert cost.charge_status == "Billed"
    with pytest.raises(ValueError):
        services.set_charge_status(db, cost, people["admin"], "Forgiven")

    plain = services.add_work_order_cost(db, wo, people["admin"], "Misc", "5", "Tape", dt.date.today())
    assert plain.charge_status is None
    with pytest.raises(ValueError):
        services.set_charge_status(db, plain, people["admin"], "Paid")


def test_repeat_repair_is_counted_on_the_same_unit_and_classification(db, people):
    unit = first_unit(db)
    make_wo(db, people["admin"], unit)
    make_wo(db, people["admin"], unit)
    today = dt.date.today()
    report = response_report(db, None, today, today)
    assert report["overall"]["count"] >= 2
    assert report["overall"]["repeats"] >= 1
    assert any(r["repeat"] for r in report["repeat_rows"])


def test_new_pages_load_for_a_manager(app, db, people, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    wo = make_wo(db, people["admin"], first_unit(db))
    services.add_work_order_cost(db, wo, people["admin"], "Misc", "40", "Filter", dt.date.today(),
                                 chargeable=True, charge_to="Unit 201 lease")
    services.add_work_order_part(db, wo, people["admin"], "Belt", "1", "9")
    db.commit()
    client = app.test_client()
    login_as(client, people["manager"])
    assert client.get("/response-times").status_code == 200
    assert client.get("/tenant-charges").status_code == 200
    assert client.get("/costs").status_code == 200
    detail = client.get(f"/work-orders/{wo.id}")
    assert detail.status_code == 200
    assert "Parts used" in detail.get_data(as_text=True)
    assert "Charged to Unit 201 lease" in detail.get_data(as_text=True)
    assert client.get("/requests?queue=review").status_code == 200


def test_viewer_cannot_open_tenant_charges_or_response_times(app, people):
    client = app.test_client()
    login_as(client, people["viewer"])
    assert client.get("/tenant-charges").status_code in (302, 403)
    assert client.get("/response-times").status_code in (302, 403)
