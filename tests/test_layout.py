"""The Ranstead layout, editing places, deleting or deactivating records, and the sidebar tree."""
from sqlalchemy import func, select

from app import layout, services
from app.models import (
    Asset, Building, ChangeHistory, Floor, LookupValue, Location, Property, Unit,
)
from tests.test_routes import login_as


def _ranstead(db):
    prop = db.scalars(select(Property).where(Property.name == "The Ranstead")).one()
    building = db.scalars(select(Building).where(
        Building.property_id == prop.id, Building.name == "Main building")).one()
    return prop, building


def _floor(db, building, level):
    return db.scalars(select(Floor).where(Floor.building_id == building.id, Floor.level == level)).one()


def _asset_type(db):
    return db.scalars(select(LookupValue).where(LookupValue.list_name == "asset_type")).first()


def test_unit_numbers_follow_the_floors():
    slots = layout.unit_slots()
    assert len(slots) == 84
    by_floor = {}
    for level, number in slots:
        by_floor.setdefault(level, []).append(number)
    assert 1 not in by_floor                                  # Floor 1 has no units
    assert by_floor[2] == [f"2{n:02d}" for n in range(1, 10)]  # 201–209
    assert by_floor[7][-1] == "709"
    assert by_floor[8] == [f"8{n:02d}" for n in range(1, 7)]   # 801–806
    assert by_floor[12][-1] == "1206"


def test_fresh_seed_has_the_ranstead_layout(db):
    prop, building = _ranstead(db)
    floor1 = _floor(db, building, 1)
    names = sorted(r.name for r in db.scalars(select(Location).where(Location.floor_id == floor1.id)))
    assert names == sorted(name for name, _ in layout.FLOOR_1_ROOMS)
    assert db.scalar(select(func.count(Location.id))) == len(layout.FLOOR_1_ROOMS)
    assert db.scalar(select(func.count(Unit.id))) == 84
    assert db.scalars(select(Unit).where(Unit.unit_number == "801")).one().floor.level == 8


def test_unused_room_is_deleted_and_used_room_is_deactivated(app, db, people):
    prop, building = _ranstead(db)
    floor1 = _floor(db, building, 1)
    free = Location(property_id=prop.id, floor_id=floor1.id, unit_id=None, name="Spare closet",
                    location_type="Room", active=True)
    used = Location(property_id=prop.id, floor_id=floor1.id, unit_id=None, name="Used closet",
                    location_type="Room", active=True)
    db.add_all([free, used])
    db.flush()
    db.add(Asset(property_id=prop.id, building_id=building.id, floor_id=floor1.id, location_id=used.id,
                 asset_type_id=_asset_type(db).id, name="Closet light", active=True))
    db.commit()
    free_id, used_id = free.id, used.id

    client = app.test_client()
    login_as(client, people["admin"])
    client.post(f"/records/location/{free_id}/delete")
    client.post(f"/records/location/{used_id}/delete")
    db.expire_all()
    assert db.get(Location, free_id) is None
    assert db.get(Location, used_id).active is False
    # The deletion is in the change history
    assert db.scalar(select(ChangeHistory).where(
        ChangeHistory.table_name == "locations", ChangeHistory.record_id == free_id,
        ChangeHistory.action == "delete")) is not None


def test_floor_with_units_is_deactivated_not_deleted(app, db, people):
    _prop, building = _ranstead(db)
    floor = _floor(db, building, 5)
    floor_id = floor.id
    client = app.test_client()
    login_as(client, people["admin"])
    client.post(f"/records/floor/{floor_id}/delete")
    db.expire_all()
    assert db.get(Floor, floor_id).active is False


def test_viewers_and_managers_cannot_delete_properties(app, db, people):
    _prop, building = _ranstead(db)
    floor = _floor(db, building, 5)
    client = app.test_client()
    login_as(client, people["viewer"])
    assert client.post(f"/records/floor/{floor.id}/delete").status_code == 403
    login_as(client, people["manager"])
    assert client.post(f"/records/property/{_prop.id}/delete").status_code == 403


def test_editing_a_unit_moves_it_and_its_equipment(app, db, people):
    _prop, building = _ranstead(db)
    unit = db.scalars(select(Unit).where(Unit.unit_number == "201")).one()
    floor8 = _floor(db, building, 8)
    asset = db.scalars(select(Asset).where(Asset.unit_id == unit.id)).first()
    unit_id, asset_id, floor8_id = unit.id, asset.id, floor8.id
    client = app.test_client()
    login_as(client, people["manager"])
    client.post(f"/units/{unit_id}/edit", data={"unit_number": "899", "floor_id": floor8_id, "active": "on"})
    db.expire_all()
    unit = db.get(Unit, unit_id)
    assert unit.unit_number == "899" and unit.floor.level == 8
    assert db.get(Asset, asset_id).floor_id == floor8_id


def test_renaming_a_room_and_moving_it_to_a_unit(app, db, people):
    prop, building = _ranstead(db)
    room = db.scalars(select(Location).where(Location.name == "Coffee Shop")).one()
    unit = db.scalars(select(Unit).where(Unit.unit_number == "202")).one()
    room_id, unit_id = room.id, unit.id
    client = app.test_client()
    login_as(client, people["manager"])
    client.post(f"/rooms/{room_id}/edit", data={
        "name": "Café", "location_type": "Common area", "where": f"unit:{unit_id}", "active": "on"})
    db.expire_all()
    room = db.get(Location, room_id)
    assert room.name == "Café" and room.unit_id == unit_id and room.floor.level == 2


def test_duplicate_unit_number_is_refused(app, db, people):
    unit = db.scalars(select(Unit).where(Unit.unit_number == "203")).one()
    unit_id = unit.id
    client = app.test_client()
    login_as(client, people["manager"])
    client.post(f"/units/{unit_id}/edit", data={"unit_number": "204", "active": "on"})
    db.expire_all()
    assert db.get(Unit, unit_id).unit_number == "203"


def test_apply_layout_renumbers_units_in_order_and_replaces_old_rooms(app, db):
    prop, building = _ranstead(db)
    floors = {f.level: f for f in db.scalars(select(Floor).where(Floor.building_id == building.id))}
    # Put the building back into the old numbering: 84 units in order, seven per floor from Floor 1.
    ordered = sorted(db.scalars(select(Unit).where(Unit.building_id == building.id)),
                     key=lambda u: (u.floor.level, u.unit_number))
    for i, unit in enumerate(ordered):
        unit.unit_number = f"{i + 1:03d}"
        services.move_unit(db, unit, floors[i // 7 + 1])
    old_first_id, old_last_id = ordered[0].id, ordered[-1].id
    # An old Floor 1 room that is in use, and an unused one.
    floor1 = floors[1]
    old_room = Location(property_id=prop.id, floor_id=floor1.id, unit_id=None, name="Laundry room",
                        location_type="Room", active=True)
    spare = Location(property_id=prop.id, floor_id=floor1.id, unit_id=None, name="Spare",
                     location_type="Room", active=True)
    db.add_all([old_room, spare])
    db.flush()
    db.add(Asset(property_id=prop.id, building_id=building.id, floor_id=floor1.id, location_id=old_room.id,
                 asset_type_id=_asset_type(db).id, name="Dryer", active=True))
    db.commit()
    old_room_id, spare_id = old_room.id, spare.id

    message = services.apply_building_layout(db, building)
    db.commit()
    db.expire_all()

    assert message.startswith("Layout applied: 84 of 84 units")
    assert db.get(Unit, old_first_id).unit_number == "201"
    assert db.get(Unit, old_first_id).floor.level == 2
    assert db.get(Unit, old_last_id).unit_number == "1206"
    assert db.get(Unit, old_last_id).floor.level == 12
    assert db.get(Location, old_room_id).active is False
    assert db.get(Location, spare_id) is None
    active_floor1 = sorted(r.name for r in db.scalars(select(Location).where(
        Location.floor_id == floor1.id, Location.active.is_(True))))
    assert active_floor1 == sorted(name for name, _ in layout.FLOOR_1_ROOMS)


def test_layout_is_administrator_only(app, db, people):
    _prop, building = _ranstead(db)
    client = app.test_client()
    login_as(client, people["manager"])
    assert client.post(f"/buildings/{building.id}/apply-layout").status_code == 403


def test_deactivated_places_are_listed_on_the_locations_page(app, db, people):
    _prop, building = _ranstead(db)
    floor = _floor(db, building, 4)
    floor.active = False
    db.commit()
    client = app.test_client()
    login_as(client, people["admin"])
    page = client.get("/locations").data
    assert b"Deactivated" in page and f"/floors/{floor.id}".encode() in page
