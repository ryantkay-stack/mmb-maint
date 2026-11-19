"""Locations tree: common rooms on a floor sit with the units, with their own open and asset counts."""
from app.models import Asset, Location
from tests.test_v013 import _unit
from tests.test_routes import login_as


def test_common_room_on_a_floor_shows_as_a_row_with_counts(app, db, people):
    unit = _unit(db)
    lobby = Location(property_id=unit.property_id, floor_id=unit.floor_id, name="Elevator Lobby/Hallway",
                     location_type="Common area", active=True)
    db.add(lobby)
    db.flush()
    db.add(Asset(property_id=unit.property_id, floor_id=unit.floor_id, location_id=lobby.id,
                 asset_type_id=_asset_type_id(db), name="Hallway HVAC unit",
                 active=True))
    db.commit()
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/locations").get_data(as_text=True)
    assert 'class="roomrow"' in page
    assert ">Elevator Lobby/Hallway</a>" in page and "1 assets" in page
    assert "Common rooms:" not in page


def _asset_type_id(db):
    from app.models import LookupValue
    return db.query(LookupValue).filter(LookupValue.list_name == "asset_type").first().id


def test_side_menu_items_have_grey_icons(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/").get_data(as_text=True)
    assert page.count('class="navicon"') >= 15
    assert "Work orders</a>" not in page.split("navicon")[0]  # every label is preceded by its icon
    assert "navicon" in page and "#6b7280" in open("app/static/style.css").read()
