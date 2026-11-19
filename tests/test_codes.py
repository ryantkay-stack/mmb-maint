"""Barcodes, QR codes, scanning, and spare parts stock in more than one place."""
import pytest

from app import services
from app.models import Asset, Floor, InventoryItem, InventoryStock, Location, Property, Unit
from tests.test_multi_property import second_property
from tests.test_routes import login_as


def test_a_code_belongs_to_one_record_and_a_record_can_have_many(db, people):
    asset = db.query(Asset).first()
    unit = db.query(Unit).first()
    services.attach_code(db, people["admin"], "ASSET-100", "asset", asset.id)
    services.attach_code(db, people["admin"], "QR-ABC-1", "asset", asset.id, code_format="qr_code")
    assert len(services.codes_for(db, "asset", asset.id)) == 2
    with pytest.raises(ValueError, match="already linked to this record"):
        services.attach_code(db, people["admin"], "ASSET-100", "asset", asset.id)
    with pytest.raises(ValueError, match="belongs to one record only"):
        services.attach_code(db, people["admin"], "ASSET-100", "unit", unit.id)


def test_lookup_finds_the_record_or_reports_it_unlinked(db, people):
    asset = db.query(Asset).first()
    services.attach_code(db, people["admin"], "SCAN-9", "asset", asset.id)
    found = services.lookup_code(db, people["admin"], "SCAN-9")
    assert found.status == "linked" and found.entity.id == asset.id and found.label == asset.name
    assert services.lookup_code(db, people["admin"], "NOT-LINKED").status == "unlinked"


def test_viewers_cannot_link_codes(db, people):
    asset = db.query(Asset).first()
    with pytest.raises(ValueError, match="manager or administrator"):
        services.attach_code(db, people["viewer"], "VIEW-1", "asset", asset.id)


def test_codes_for_another_property_are_hidden(db, people):
    prop, unit = second_property(db)
    services.attach_code(db, people["admin"], "OAK-UNIT-1", "unit", unit.id)
    assert services.lookup_code(db, people["manager"], "OAK-UNIT-1").status == "hidden"
    with pytest.raises(ValueError, match="isn't available to you"):
        services.attach_code(db, people["manager"], "OAK-UNIT-2", "unit", unit.id)


def test_deleting_a_record_removes_its_codes(db, people):
    asset = Asset(property_id=db.query(Property).first().id, asset_type_id=services.lookup_options(db, "asset_type")[0].id,
                  name="Temporary asset", active=True)
    db.add(asset)
    db.commit()
    services.attach_code(db, people["admin"], "TEMP-1", "asset", asset.id)
    services.remove_record(db, asset)
    db.commit()
    assert services.find_code(db, "TEMP-1") is None


def test_scan_lookup_redirects_to_the_record(app, people, db):
    asset = db.query(Asset).first()
    services.attach_code(db, people["admin"], "ROUTE-1", "asset", asset.id)
    client = app.test_client()
    login_as(client, people["admin"])
    response = client.get("/scan/lookup?code=ROUTE-1")
    assert response.status_code == 302 and f"/assets/{asset.id}" in response.headers["Location"]
    unknown = client.get("/scan/lookup?code=UNKNOWN-CODE")
    assert unknown.status_code == 200 and b"isn't linked yet" in unknown.data
    assert client.get("/scan").status_code == 200


def test_create_an_asset_from_a_scan_links_the_code(app, people, db):
    client = app.test_client()
    login_as(client, people["admin"])
    type_id = services.lookup_options(db, "asset_type")[0].id
    floor = db.query(Floor).first()
    response = client.post("/scan/create", data={
        "kind": "asset", "code": "NEW-ASSET-7", "name": "Scanned boiler",
        "asset_type_id": type_id, "where": f"floor:{floor.id}"})
    assert response.status_code == 302
    link = services.find_code(db, "NEW-ASSET-7")
    assert link is not None and link.entity_type == "asset"
    assert db.get(Asset, link.entity_id).name == "Scanned boiler"


def test_inventory_item_can_be_kept_in_many_places_with_prices(app, people, db):
    prop = db.query(Property).first()
    rooms = db.query(Location).filter(Location.property_id == prop.id).limit(2).all()
    item = InventoryItem(property_id=prop.id, name="Filter 20x25", item_number="F-2025",
                         description="MERV 11 pleated filter", minimum_quantity=4, active=True)
    db.add(item)
    db.commit()
    client = app.test_client()
    login_as(client, people["admin"])
    client.post(f"/inventory/{item.id}/stock", data={"location_id": rooms[0].id, "row": "A", "bin": "3",
                                                     "quantity": "5", "unit_price": "12.50"})
    client.post(f"/inventory/{item.id}/stock", data={"location_id": rooms[1].id, "row": "B", "bin": "1",
                                                     "quantity": "2", "unit_price": "11.00"})
    db.expire_all()
    assert services.total_on_hand(item, db) == 7
    assert services.stock_value(item, db) == round(5 * 12.5 + 2 * 11, 2)
    assert len(db.query(InventoryStock).filter(InventoryStock.item_id == item.id).all()) == 2


def test_stock_change_needs_a_reason_and_cannot_go_below_zero(app, people, db):
    prop = db.query(Property).first()
    item = InventoryItem(property_id=prop.id, name="Belt", active=True)
    db.add(item)
    db.flush()
    row = InventoryStock(property_id=prop.id, item_id=item.id, quantity=5, unit_price=3)
    db.add(row)
    db.commit()
    client = app.test_client()
    login_as(client, people["admin"])
    client.post(f"/inventory/{item.id}/stock/{row.id}", data={"change": "-9", "reason": "used"})
    client.post(f"/inventory/{item.id}/stock/{row.id}", data={"change": "-2", "reason": ""})
    db.expire_all()
    assert db.get(InventoryStock, row.id).quantity == 5
    client.post(f"/inventory/{item.id}/stock/{row.id}", data={"change": "-2", "reason": "Used on WO"})
    db.expire_all()
    assert db.get(InventoryStock, row.id).quantity == 3


def test_stock_place_must_be_at_the_items_property(db):
    prop = db.query(Property).first()
    other, unit = second_property(db)
    room = Location(property_id=other.id, floor_id=unit.floor_id, unit_id=unit.id, name="Oak utility room")
    db.add(room)
    item = InventoryItem(property_id=prop.id, name="Gasket", active=True)
    db.add(item)
    db.commit()
    with pytest.raises(ValueError, match="at this property"):
        services.check_stock_place(db, item, room.id)


def test_inventory_and_code_panels_render(app, people, db):
    prop = db.query(Property).first()
    item = InventoryItem(property_id=prop.id, name="Render check part", active=True)
    db.add(item)
    db.commit()
    asset = db.query(Asset).first()
    unit = db.query(Unit).first()
    services.attach_code(db, people["admin"], "RENDER-A", "asset", asset.id)
    client = app.test_client()
    login_as(client, people["admin"])
    assert client.get("/inventory").status_code == 200
    detail = client.get(f"/inventory/{item.id}")
    assert detail.status_code == 200 and b"Where it" in detail.data
    asset_page = client.get(f"/assets/{asset.id}")
    assert asset_page.status_code == 200 and b"RENDER-A" in asset_page.data
    assert client.get(f"/units/{unit.id}").status_code == 200
    assert client.get("/scan").status_code == 200
