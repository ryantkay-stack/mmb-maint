"""0.11 follow-ups: work orders from a scan, parts from stock, low stock, labels, hosted settings,
sign-in lockout and command, and editing time entries."""
import datetime as dt

import pytest

from app import create_app, services
from app.models import Asset, InventoryItem, InventoryStock, Property, TimeEntry, Unit, User, WorkOrder
from app import routes as app_routes
from tests import test_routes
from tests.test_routes import login_as


def _first_work_order(db, actor=None):
    """A work order to work on. The seeded data has none, so one is made here."""
    from app.models import Unit
    from tests.test_multi_property import make_wo_at
    existing = db.query(WorkOrder).first()
    if existing is not None:
        return existing
    return make_wo_at(db, actor or db.query(User).filter(User.role == "Administrator").first(), db.query(Unit).first())


def test_a_scanned_code_can_start_a_new_work_order(app, people, db):
    client = app.test_client()
    login_as(client, people["admin"])
    page = client.get("/work-orders/new?code=WO-SCAN-1")
    assert page.status_code == 200 and b"WO-SCAN-1" in page.data
    asset = db.query(Asset).first()
    classification = services.get_lookup(db, "classification", "Corrective")
    unit = db.query(Unit).first()
    response = client.post("/work-orders/new", data={
        "code": "WO-SCAN-1", "title": "Scanned leak", "priority": "Normal",
        "classification_id": classification.id, "asset_id": asset.id, "where": f"unit:{unit.id}",
    })
    assert response.status_code == 302
    link = services.find_code(db, "WO-SCAN-1")
    assert link is not None and link.entity_type == "work_order"
    lookup = client.get("/scan/lookup?code=WO-SCAN-1")
    assert lookup.status_code == 302 and "/work-orders/" in lookup.headers["Location"]


def test_parts_taken_from_stock_reduce_it_and_removing_them_puts_it_back(app, people, db):
    wo = _first_work_order(db, people['admin'])
    prop = db.get(Property, wo.property_id)
    item = InventoryItem(property_id=prop.id, name="Test belt", active=True)
    db.add(item)
    db.flush()
    stock = InventoryStock(property_id=prop.id, item_id=item.id, quantity=5, unit_price=4)
    db.add(stock)
    db.commit()
    user = people["admin"]
    services.add_work_order_part(db, wo, user, "Test belt", "2", "4", None, stock_id=stock.id)
    db.commit()
    db.expire_all()
    assert db.get(InventoryStock, stock.id).quantity == 3
    with pytest.raises(ValueError, match="Only 3 in that place"):
        services.add_work_order_part(db, wo, user, "Test belt", "10", "4", None, stock_id=stock.id)
    db.rollback()
    from app.models import WorkOrderPart
    part = db.query(WorkOrderPart).filter(WorkOrderPart.stock_id == stock.id).one()
    services.remove_work_order_part(db, wo, part, user)
    db.commit()
    db.expire_all()
    assert db.get(InventoryStock, stock.id).quantity == 5


def test_low_stock_filter_lists_only_parts_at_or_below_minimum(app, people, db):
    prop = db.query(Property).first()
    low = InventoryItem(property_id=prop.id, name="Low part", minimum_quantity=4, active=True)
    fine = InventoryItem(property_id=prop.id, name="Plenty part", minimum_quantity=4, active=True)
    db.add_all([low, fine])
    db.flush()
    db.add_all([InventoryStock(property_id=prop.id, item_id=low.id, quantity=2),
                InventoryStock(property_id=prop.id, item_id=fine.id, quantity=10)])
    db.commit()
    client = app.test_client()
    login_as(client, people["admin"])
    page = client.get("/inventory?low=1").data.decode()
    assert "Low part" in page and "Plenty part" not in page


def test_labels_print_for_a_generated_code(app, people, db):
    asset = db.query(Asset).first()
    client = app.test_client()
    login_as(client, people["admin"])
    client.post("/codes/generate", data={"entity_kind": "asset", "entity_id": asset.id})
    code = services.codes_for(db, "asset", asset.id)[-1]
    assert code.value.startswith("MMB-")
    qr = client.get(f"/labels?codes={code.id}")
    assert qr.status_code == 200 and b"<svg" in qr.data and code.value.encode() in qr.data
    bar = client.get(f"/labels?codes={code.id}&style=barcode")
    assert bar.status_code == 200 and b"<svg" in bar.data


def test_hosted_mode_refuses_the_default_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_HOSTED", "1")
    with pytest.raises(RuntimeError, match="MMB_SECRET_KEY"):
        create_app({"SECRET_KEY": "dev-only-change-me", "DATABASE_URL": f"sqlite:///{tmp_path / 'h.db'}",
                    "UPLOAD_FOLDER": str(tmp_path / "up")})


def test_hosted_mode_sets_secure_cookies_and_a_session_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_HOSTED", "1")
    app = create_app({"SECRET_KEY": "k" * 40, "DATABASE_URL": f"sqlite:///{tmp_path / 'h2.db'}",
                      "UPLOAD_FOLDER": str(tmp_path / "up")})
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["PERMANENT_SESSION_LIFETIME"].total_seconds() == 8 * 3600


def test_local_install_keeps_its_cookie_settings(app):
    assert app.config["SESSION_COOKIE_SECURE"] is False
    assert app.config["HOSTED"] is False


def test_repeated_wrong_passwords_lock_the_name_then_the_right_one_is_refused(app, people, db):
    services.set_sign_in(people["manager"], "lockme", "correct-horse-1")
    db.commit()
    app_routes._failures.clear()
    client = app.test_client()
    for _ in range(5):
        client.post("/login", data={"login_name": "lockme", "password": "wrong-guess-1"})
    response = client.post("/login", data={"login_name": "lockme", "password": "correct-horse-1"})
    assert b"Too many failed attempts" in response.data
    app_routes._failures.clear()


def test_set_sign_in_command_creates_the_emergency_account(app, db):
    runner = app.test_cli_runner()
    result = runner.invoke(args=["set-sign-in", "emergency"], input="emergency-pass-1\nemergency-pass-1\n")
    assert result.exit_code == 0, result.output
    assert services.authenticate(db, "emergency", "emergency-pass-1") is not None
    assert services.authenticate(db, "emergency", "wrong") is None


def test_time_entry_can_be_changed_and_its_cost_recalculated(app, people, db):
    wo = _first_work_order(db, people['admin'])
    user = people["hvac"]
    user.hourly_rate = 40.0
    db.commit()
    entry = services.add_time_entry(db, wo, user, dt.date(2026, 10, 19), 60, "first pass")
    db.commit()
    client = app.test_client()
    login_as(client, user)
    client.post(f"/work-orders/{wo.id}/time/{entry.id}/edit",
                data={"work_date": "2026-10-19", "hours": "1.5", "notes": "corrected"})
    db.expire_all()
    changed = db.get(TimeEntry, entry.id)
    assert changed.minutes == 90 and changed.labor_cost == 60.0 and changed.notes == "corrected"


def test_someone_else_cannot_change_a_time_entry(app, people, db):
    wo = _first_work_order(db, people['admin'])
    entry = services.add_time_entry(db, wo, people["admin"], dt.date(2026, 10, 19), 30, "admin's time")
    db.commit()
    client = app.test_client()
    login_as(client, people["maint"])
    client.post(f"/work-orders/{wo.id}/time/{entry.id}/delete")
    db.expire_all()
    assert db.get(TimeEntry, entry.id) is not None
