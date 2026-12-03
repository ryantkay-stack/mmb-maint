"""Audit log (field-level history) and the archive of deleted records."""
from sqlalchemy import select

from app.models import ArchivedRecord, ChangeHistory, Document, Location, Property
from tests.test_routes import login_as


def test_audit_log_shows_old_and_new_value_per_field(app, db, people):
    client = app.test_client()
    login_as(client, people["admin"])
    prop_id = db.scalars(select(Property)).first().id
    client.post(f"/properties/{prop_id}/edit", data={
        "name": "The Ranstead", "address": "2 New Street", "active": "on"})
    page = client.get("/audit-log?table=properties").data
    assert b"address" in page and b"2 New Street" in page
    assert b"1813 Ranstead" in page            # the old value is shown too
    assert b"Site Administrator" in page                     # who made the change


def test_audit_log_filters_by_record(app, db, people):
    client = app.test_client()
    login_as(client, people["admin"])
    prop_id = db.scalars(select(Property)).first().id
    client.post(f"/properties/{prop_id}/edit", data={"name": "The Ranstead", "address": "X", "active": "on"})
    filtered = client.get(f"/audit-log?record={prop_id}").data
    assert b"address" in filtered
    assert client.get(f"/audit-log?record=nobody").data.count(b"<tr>") <= 1


def test_deleted_room_is_archived_and_linked_to_audit_log(app, db, people):
    room = db.scalars(select(Location).where(Location.name == "Mailroom")).one()
    room_id, label = room.id, room.name
    client = app.test_client()
    login_as(client, people["admin"])
    client.post(f"/records/location/{room_id}/delete")
    db.expire_all()
    assert db.get(Location, room_id) is None
    archived = db.scalars(select(ArchivedRecord).where(ArchivedRecord.record_id == room_id)).one()
    assert archived.label == label and archived.table_name == "locations"
    assert label.encode() in client.get("/archive").data
    assert f"/archive/{archived.id}".encode() in client.get("/audit-log").data
    assert b"Fields when deleted" in client.get(f"/archive/{archived.id}").data
    history = db.scalars(select(ChangeHistory).where(
        ChangeHistory.record_id == room_id, ChangeHistory.action == "delete")).all()
    assert len(history) == 1 and history[0].record_label == label


def test_deleted_record_keeps_its_attached_file_list(app, db, people):
    room = db.scalars(select(Location).where(Location.name == "Coffee Shop")).one()
    db.add(Document(parent_type="location", parent_id=room.id, file_name="menu.pdf",
                    stored_name="menu-test.pdf", content_type="application/pdf"))
    db.commit()
    room_id = room.id
    client = app.test_client()
    login_as(client, people["admin"])
    client.post(f"/records/location/{room_id}/delete")
    db.expire_all()
    archived = db.scalars(select(ArchivedRecord).where(ArchivedRecord.record_id == room_id)).one()
    assert b"menu.pdf" in client.get(f"/archive/{archived.id}").data
    assert db.scalars(select(Document).where(Document.parent_id == room_id)).first() is None


def test_archive_and_audit_log_are_admin_only(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    assert client.get("/archive").status_code == 403
    assert client.get("/audit-log").status_code == 403


def test_public_form_has_no_emergency_notice(app):
    page = app.test_client().get("/request").data
    assert b"Don't wait for this form" not in page


def test_layout_preview_is_gone(app, db, people):
    from app.models import Building
    building = db.scalars(select(Building)).first()
    client = app.test_client()
    login_as(client, people["admin"])
    assert client.get(f"/buildings/{building.id}/layout").status_code == 404
