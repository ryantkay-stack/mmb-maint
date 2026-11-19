from sqlalchemy import func, select

from app.models import Floor, LookupValue, Location, Property, ServiceRequest, Unit, WorkOrder
from tests.test_routes import login_as


def _outbox_files(folder):
    return sorted(p.name for p in folder.glob("*.eml"))


def _public_post(client, where, **overrides):
    data = {
        "where": where, "area": "",
        "title": "Kitchen faucet dripping", "description": "Drips constantly, wastes water.",
        "urgency": "Normal", "permission_to_enter": "Yes",
        "requester_name": "Test Tenant", "requester_email": "tenant@example.com",
        "requester_phone": "215-555-0100", "website": "",
    }
    data.update(overrides)
    return client.post("/request", data=data, follow_redirects=False)


def _unit_one(db):
    return db.scalars(select(Unit).where(Unit.unit_number == "201")).one()


def _laundry(db):
    return db.scalars(select(Location).where(Location.name == "Mailroom")).one()


def test_public_form_has_no_staff_navigation(app, db):
    client = app.test_client()
    page = client.get("/request")
    assert page.status_code == 200
    assert b"Working as" not in page.data
    assert b"Request maintenance" in page.data


def test_form_shows_drill_down_tree_from_property_to_unit_and_room(app, db):
    client = app.test_client()
    page = client.get("/request")
    assert b'class="tree-pick"' in page.data
    for text in (b"Main building", b"Floor 1", b"Unit 201", b"Mailroom"):
        assert text in page.data
    assert b'value="unit:' in page.data and b'value="location:' in page.data


def test_public_request_is_recorded_and_emailed_but_is_not_a_work_order(app, db, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    before_wo = db.scalar(select(func.count(WorkOrder.id)))
    unit = _unit_one(db)
    response = _public_post(client, f"unit:{unit.id}")
    assert response.status_code == 302
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "tenant@example.com")).one()
    assert req.status == "New" and req.number.startswith("RANS-RQ-") and req.work_order_id is None
    assert db.scalar(select(func.count(WorkOrder.id))) == before_wo
    files = _outbox_files(tmp_path)
    assert len(files) == 1 and "tenant_example_com" in files[0]


def test_unit_request_stores_the_full_location_chain(app, db, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    unit = _unit_one(db)
    _public_post(client, f"unit:{unit.id}", requester_email="chain@example.com")
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "chain@example.com")).one()
    assert req.unit_id == unit.id
    assert req.floor_id == unit.floor_id and req.building_id == unit.building_id
    assert req.property_id == unit.property_id and req.location_id is None


def test_common_room_request_stores_room_and_floor(app, db, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    laundry = _laundry(db)
    _public_post(client, f"location:{laundry.id}", requester_email="laundry@example.com")
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "laundry@example.com")).one()
    assert req.location_id == laundry.id and req.unit_id is None and req.floor_id == laundry.floor_id


def test_missing_or_bogus_location_is_refused(app, db, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    before = db.scalar(select(func.count(ServiceRequest.id)))
    assert _public_post(client, "", requester_email="a@example.com").status_code == 400
    assert _public_post(client, "unit:not-a-real-id", requester_email="b@example.com").status_code == 400
    db.expire_all()
    assert db.scalar(select(func.count(ServiceRequest.id))) == before


def test_honeypot_field_silently_drops_bots(app, db, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    before = db.scalar(select(func.count(ServiceRequest.id)))
    _public_post(client, f"unit:{_unit_one(db).id}", website="http://spam.example")
    db.expire_all()
    assert db.scalar(select(func.count(ServiceRequest.id))) == before


def test_bad_email_is_refused(app, db, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    before = db.scalar(select(func.count(ServiceRequest.id)))
    response = _public_post(client, f"unit:{_unit_one(db).id}", requester_email="not-an-email")
    assert response.status_code == 400
    db.expire_all()
    assert db.scalar(select(func.count(ServiceRequest.id))) == before


def test_accepting_creates_work_order_at_the_same_place_and_emails_requester(app, db, people, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    unit = _unit_one(db)
    _public_post(client, f"unit:{unit.id}", requester_email="accept@example.com")
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "accept@example.com")).one()
    login_as(client, people["manager"])
    corrective = db.scalars(select(LookupValue).where(
        LookupValue.list_name == "classification", LookupValue.value == "Corrective")).one()
    response = client.post(f"/requests/{req.id}/accept", data={
        "classification_id": corrective.id, "priority": "High", "assignee": "",
    })
    assert response.status_code == 302
    db.expire_all()
    req = db.get(ServiceRequest, req.id)
    assert req.status == "Accepted" and req.work_order_id
    wo = db.get(WorkOrder, req.work_order_id)
    assert wo.number.startswith("RANS-WO-") and wo.title == "Kitchen faucet dripping"
    assert wo.unit_id == unit.id and wo.floor_id == unit.floor_id and wo.priority == "High"
    assert "accept@example.com" in wo.description
    emails = [(tmp_path / name).read_text() for name in _outbox_files(tmp_path)]
    assert len(emails) == 2  # receipt, then acceptance
    assert wo.number in emails[-1] and "being worked on" in emails[-1]


def test_accepted_room_request_creates_work_order_at_that_room(app, db, people, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    laundry = _laundry(db)
    _public_post(client, f"location:{laundry.id}", requester_email="room@example.com")
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "room@example.com")).one()
    login_as(client, people["manager"])
    corrective = db.scalars(select(LookupValue).where(
        LookupValue.list_name == "classification", LookupValue.value == "Corrective")).one()
    client.post(f"/requests/{req.id}/accept", data={"classification_id": corrective.id, "priority": "Normal"})
    db.expire_all()
    wo = db.get(WorkOrder, db.get(ServiceRequest, req.id).work_order_id)
    assert wo.location_id == laundry.id and wo.floor_id == laundry.floor_id


def test_rejecting_requires_reason_and_tells_requester(app, db, people, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    _public_post(client, f"unit:{_unit_one(db).id}", requester_email="reject@example.com")
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "reject@example.com")).one()
    login_as(client, people["manager"])
    client.post(f"/requests/{req.id}/reject", data={"reason": "   "})
    db.expire_all()
    assert db.get(ServiceRequest, req.id).status == "New"
    client.post(f"/requests/{req.id}/reject", data={"reason": "Duplicate of RQ-000001"})
    db.expire_all()
    req = db.get(ServiceRequest, req.id)
    assert req.status == "Rejected" and req.reject_reason == "Duplicate of RQ-000001"
    assert req.work_order_id is None
    assert "Duplicate of RQ-000001" in (tmp_path / _outbox_files(tmp_path)[-1]).read_text()


def test_decided_request_cannot_be_decided_again(app, db, people, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    _public_post(client, f"unit:{_unit_one(db).id}", requester_email="once@example.com")
    req = db.scalars(select(ServiceRequest).where(ServiceRequest.requester_email == "once@example.com")).one()
    login_as(client, people["manager"])
    client.post(f"/requests/{req.id}/reject", data={"reason": "Not ours"})
    client.post(f"/requests/{req.id}/reject", data={"reason": "Changed my mind"})
    db.expire_all()
    assert db.get(ServiceRequest, req.id).reject_reason == "Not ours"


def test_queue_shows_full_location_path(app, db, people, tmp_path, monkeypatch):
    monkeypatch.setenv("MMB_OUTBOX", str(tmp_path))
    client = app.test_client()
    _public_post(client, f"unit:{_unit_one(db).id}", requester_email="queue@example.com")
    login_as(client, people["manager"])
    page = client.get("/requests?status=New")
    assert page.status_code == 200
    assert b"Unit 201" in page.data and b"Main building" in page.data


def test_only_managers_see_the_queue(app, db, people):
    client = app.test_client()
    login_as(client, people["hvac"])
    assert client.get("/requests").status_code == 403
    login_as(client, people["manager"])
    assert client.get("/requests").status_code == 200
