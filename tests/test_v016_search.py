"""Search: type-ahead on the header search box, and search boxes on the Assets and Inventory lists."""
import json

from app import services
from app.models import Asset, InventoryItem, Property
from tests.test_multi_property import ranstead
from tests.test_routes import login_as


def _asset(db, name, **fields):
    prop = ranstead(db)
    a = Asset(property_id=prop.id, asset_type_id=services.lookup_options(db, "asset_type")[0].id,
              name=name, active=True, **fields)
    db.add(a)
    db.commit()
    return a


def _suggest(client, q):
    response = client.get("/search/suggest", query_string={"q": q})
    assert response.status_code == 200
    return json.loads(response.get_data(as_text=True))


def test_type_ahead_waits_for_three_characters(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    assert _suggest(client, "")["items"] == []
    assert _suggest(client, "Ra")["items"] == []
    assert _suggest(client, "Ran")["items"] != []


def test_type_ahead_shows_at_most_ten_then_a_view_all_link(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    data = _suggest(client, "Unit")  # many units match
    assert len(data["items"]) == 10
    assert data["all_url"].endswith("/search?q=Unit")
    assert all(item["group"] and item["title"] and item["url"] for item in data["items"])


def test_type_ahead_respects_what_the_person_can_see(app, db, people):
    client = app.test_client()
    login_as(client, people["viewer"])
    data = _suggest(client, "Ranstead")
    assert all(item["group"] not in ("Requests", "PM schedules", "Vendors", "People") for item in data["items"])


def test_type_ahead_items_open_their_records(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    items = _suggest(client, "Ranstead")["items"]
    prop = db.query(Property).filter(Property.name.ilike("%ranstead%")).first()
    assert any(item["url"] == f"/properties/{prop.id}" for item in items)


def test_full_search_page_still_works(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/search", query_string={"q": "Ranstead"}).get_data(as_text=True)
    assert "Properties" in page


def test_assets_list_search_by_name_make_and_serial(app, db, people):
    _asset(db, "Zebra pump", make="Acme", serial_number="SN-4471")
    _asset(db, "Quiet unit")
    client = app.test_client()
    login_as(client, people["manager"])
    by_name = client.get("/assets", query_string={"q": "zebra"}).get_data(as_text=True)
    assert ">Zebra pump</a>" in by_name and ">Quiet unit</a>" not in by_name
    by_make = client.get("/assets", query_string={"q": "Acme"}).get_data(as_text=True)
    assert ">Zebra pump</a>" in by_make
    by_serial = client.get("/assets", query_string={"q": "4471"}).get_data(as_text=True)
    assert ">Zebra pump</a>" in by_serial and ">Quiet unit</a>" not in by_serial


def test_assets_search_keeps_its_text_and_clears(app, db, people):
    _asset(db, "Zebra pump")
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/assets", query_string={"q": "zebra"}).get_data(as_text=True)
    assert 'name="q" value="zebra"' in page
    assert "Clear search" in page
    assert "Clear search" not in client.get("/assets").get_data(as_text=True)


def test_inventory_list_search_by_item_number(app, db, people):
    prop = ranstead(db)
    db.add(InventoryItem(property_id=prop.id, name="Furnace filter", item_number="FLT-9900", active=True))
    db.add(InventoryItem(property_id=prop.id, name="Light bulb", item_number="BLB-100", active=True))
    db.commit()
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/inventory", query_string={"q": "FLT-9900"}).get_data(as_text=True)
    assert "Furnace filter" in page and "Light bulb" not in page
    page = client.get("/inventory", query_string={"q": "filter"}).get_data(as_text=True)
    assert "Furnace filter" in page
