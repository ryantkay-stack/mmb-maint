from sqlalchemy import select

from sqlalchemy import func

from app.models import Document, Unit, WorkOrder


def first_unit_for_routes(db):
    return db.scalars(select(Unit).order_by(Unit.unit_number)).first()

PAGES = [
    "/", "/work-orders", "/work-orders/new", "/units", "/assets", "/pm",
    "/lookups", "/lookups/classification", "/users", "/vendors",
    "/locations", "/export/work-orders.xlsx",
]


def login_as(client, user):
    client.post("/act-as", data={"user_id": user.id})


def test_admin_can_load_every_page(app, people):
    client = app.test_client()
    login_as(client, people["admin"])
    for path in PAGES:
        response = client.get(path)
        assert response.status_code == 200, f"{path} returned {response.status_code}"


def test_technician_gets_dashboard_and_is_blocked_from_admin_pages(app, people):
    client = app.test_client()
    login_as(client, people["hvac"])
    assert client.get("/").status_code == 200
    assert client.get("/work-orders").status_code == 200
    assert client.get("/users").status_code == 403
    assert client.get("/lookups").status_code == 403
    assert client.get("/pm").status_code == 403


def test_viewer_cannot_create_work_orders(app, people):
    client = app.test_client()
    login_as(client, people["viewer"])
    assert client.get("/work-orders/new").status_code == 403


def test_manager_full_workflow_from_forms(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])

    from app import services
    unit = db.scalars(select(Unit).order_by(Unit.unit_number)).first()
    corrective = services.get_lookup(db, "classification", "Corrective")
    condition = services.get_lookup(db, "failure_condition", "Not cooling")
    mode = services.get_lookup(db, "failure_mode", "Clogged filter")
    action = services.get_lookup(db, "failure_action", "Replaced filter")
    assignee = f"user:{people['hvac'].id}"

    response = client.post("/work-orders/new", data={
        "where": f"unit:{unit.id}",
        "classification_id": corrective.id,
        "priority": "High",
        "title": "Hallway unit not cooling",
        "assignee": assignee,
        "condition_id": condition.id,
    })
    assert response.status_code == 302
    wo = db.scalars(select(WorkOrder).where(WorkOrder.title == "Hallway unit not cooling")).one()

    # Technician records time and completes checklist-free corrective work.
    response = client.post(f"/work-orders/{wo.id}/status", data={"status": "In progress"})
    assert response.status_code == 302

    # Completion is refused while the corrective work is not fully coded.
    response = client.post(f"/work-orders/{wo.id}/complete", data={"completion_notes": "Replaced filter"})
    assert response.status_code == 302
    db.expire_all()
    wo = db.get(WorkOrder, wo.id)
    assert wo.status == "In progress"

    # The edit form always submits every field, so include the condition as well.
    client.post(f"/work-orders/{wo.id}/edit", data={
        "title": wo.title, "priority": "High", "condition_id": condition.id,
        "failure_mode_id": mode.id, "action_id": action.id,
    })
    client.post(f"/work-orders/{wo.id}/complete", data={"completion_notes": "Replaced filter"})
    db.expire_all()
    wo = db.get(WorkOrder, wo.id)
    assert wo.status == "Completed"
    assert wo.completion_notes == "Replaced filter"


def test_export_contains_work_order_rows(app, people):
    client = app.test_client()
    login_as(client, people["admin"])
    response = client.get("/export/work-orders.xlsx")
    assert response.status_code == 200
    assert response.mimetype == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def test_technician_cannot_open_work_order_assigned_to_someone_else(app, db, people):
    from app import services
    unit = db.scalars(select(Unit).order_by(Unit.unit_number)).first()
    wo = services.create_work_order(db, {
        "where": f"unit:{unit.id}",
        "classification_id": services.get_lookup(db, "classification", "Other").id,
        "priority": "Low", "title": "Private assignment",
        "assignments": [("user", people["maint"].id)],
    }, people["admin"])
    db.commit()
    client = app.test_client()
    login_as(client, people["hvac"])
    assert client.get(f"/work-orders/{wo.id}").status_code == 404


def test_hierarchy_drills_down_to_floor_unit_and_room(app, db, people):
    from app.models import Floor, Location
    client = app.test_client()
    login_as(client, people["admin"])
    tree = client.get("/locations")
    assert tree.status_code == 200
    assert b"Basement" in tree.data and b"Floor 12" in tree.data
    floor = db.scalars(select(Floor).where(Floor.level == 3)).one()
    assert client.get(f"/floors/{floor.id}").status_code == 200
    unit = db.scalars(select(Unit).where(Unit.floor_id == floor.id)).first()
    assert client.get(f"/units/{unit.id}").status_code == 200
    response = client.post("/rooms", data={"where": f"unit:{unit.id}", "name": "Den", "location_type": "Room"})
    assert response.status_code == 302
    room = db.scalars(select(Location).where(Location.name == "Den")).one()
    assert room.unit_id == unit.id and room.floor_id == floor.id
    assert client.get(f"/rooms/{room.id}").status_code == 200


def test_work_order_and_asset_show_breadcrumb(app, db, people):
    from app import services
    from app.models import Asset
    client = app.test_client()
    login_as(client, people["admin"])
    asset = db.scalars(select(Asset).where(Asset.floor_id.is_not(None))).first()
    response = client.get(f"/assets/{asset.id}")
    assert response.status_code == 200
    assert b"crumbs" in response.data


PNG_BYTES = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)


def test_manager_can_add_phone_photo_to_unit_and_see_it_inline(app, db, people):
    import io
    client = app.test_client()
    login_as(client, people["manager"])
    unit = first_unit_for_routes(db)
    response = client.post(
        f"/documents/unit/{unit.id}",
        data={"camera": (io.BytesIO(PNG_BYTES), "IMG_0001.png", "image/png")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 302
    doc = db.scalars(select(Document).where(Document.parent_type == "unit", Document.parent_id == unit.id)).all()[-1]
    assert doc.file_name == "IMG_0001.png"
    inline = client.get(f"/documents/{doc.id}?inline=1")
    assert inline.status_code == 200
    assert inline.headers.get("Content-Disposition", "").startswith("inline")
    page = client.get(f"/units/{unit.id}")
    assert f"/documents/{doc.id}?inline=1".encode() in page.data


def test_disallowed_file_type_is_rejected(app, db, people):
    import io
    client = app.test_client()
    login_as(client, people["manager"])
    unit = first_unit_for_routes(db)
    before = db.scalar(select(func.count(Document.id)))
    client.post(f"/documents/unit/{unit.id}",
                data={"file": (io.BytesIO(b"MZ"), "tool.exe", "application/octet-stream")},
                content_type="multipart/form-data")
    db.expire_all()
    assert db.scalar(select(func.count(Document.id))) == before


def test_viewer_cannot_add_photos(app, db, people):
    import io
    client = app.test_client()
    login_as(client, people["viewer"])
    unit = first_unit_for_routes(db)
    response = client.post(f"/documents/unit/{unit.id}",
                           data={"file": (io.BytesIO(PNG_BYTES), "a.png", "image/png")},
                           content_type="multipart/form-data")
    assert response.status_code == 404


def test_every_entity_page_has_photo_and_document_panel(app, db, people):
    from app.models import Asset, Building, Floor, Location, PMSchedule, Property, Vendor
    client = app.test_client()
    login_as(client, people["admin"])
    prop = db.scalars(select(Property)).first()
    building = db.scalars(select(Building)).first()
    floor = db.scalars(select(Floor)).first()
    room_id = db.scalars(select(Location)).first()
    schedule = db.scalars(select(PMSchedule)).first()
    asset = db.scalars(select(Asset)).first()
    pages = [f"/properties/{prop.id}", f"/buildings/{building.id}", f"/floors/{floor.id}",
             f"/rooms/{room_id.id}", f"/pm/{schedule.id}", f"/users/{people['admin'].id}",
             f"/assets/{asset.id}"]
    for path in pages:
        response = client.get(path)
        assert response.status_code == 200, path
        assert b'id="documents"' in response.data, path
    vendor = Vendor(company_name="Test Plumbing", status="Active")
    db.add(vendor)
    db.commit()
    assert client.get(f"/vendors/{vendor.id}").status_code == 200


def test_admin_can_add_another_property_and_it_appears(app, db, people):
    from app.models import Property
    client = app.test_client()
    login_as(client, people["admin"])
    response = client.post("/properties", data={"name": "Second Street Apartments",
                                                "address": "200 Example Ave, Philadelphia, PA 19104"})
    assert response.status_code == 302
    prop = db.scalars(select(Property).where(Property.name == "Second Street Apartments")).one()
    assert prop.address == "200 Example Ave, Philadelphia, PA 19104"
    assert b"Second Street Apartments" in client.get("/locations").data
    assert client.get(f"/properties/{prop.id}").status_code == 200


def test_property_needs_name_and_address(app, db, people):
    from app.models import Property
    client = app.test_client()
    login_as(client, people["admin"])
    before = db.scalar(select(func.count(Property.id)))
    client.post("/properties", data={"name": "No Address Place", "address": "  "})
    db.expire_all()
    assert db.scalar(select(func.count(Property.id))) == before


def test_manager_cannot_add_property(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    response = client.post("/properties", data={"name": "X", "address": "Y"})
    assert response.status_code == 403


def test_new_work_order_page_offers_drill_down_location_picker(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/work-orders/new")
    assert page.status_code == 200
    assert b'class="tree-pick"' in page.data
    assert b"The Ranstead" in page.data and b"Unit 201" in page.data and b'value="unit:' in page.data


def test_new_work_order_page_prefills_picker_from_unit_link(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    unit = db.scalars(select(Unit).where(Unit.unit_number == "201")).one()
    page = client.get(f"/work-orders/new?where=unit:{unit.id}")
    assert f'value="unit:{unit.id}" checked'.encode() in page.data


def test_work_order_from_picker_lands_at_chosen_room(app, db, people):
    from app.models import Location, WorkOrder, LookupValue
    client = app.test_client()
    login_as(client, people["manager"])
    laundry = db.scalars(select(Location).where(Location.name == "Mailroom")).one()
    corrective = db.scalars(select(LookupValue).where(
        LookupValue.list_name == "classification", LookupValue.value == "Corrective")).one()
    response = client.post("/work-orders/new", data={
        "where": f"location:{laundry.id}", "classification_id": corrective.id,
        "priority": "Normal", "title": "Dryer not heating",
    })
    assert response.status_code == 302
    wo = db.scalars(select(WorkOrder).where(WorkOrder.title == "Dryer not heating")).one()
    assert wo.location_id == laundry.id and wo.floor_id == laundry.floor_id


def test_search_finds_units_assets_and_work_orders_by_keyword(app, db, people):
    from app import services
    from app.models import Asset, Unit
    client = app.test_client()
    login_as(client, people["admin"])
    unit = db.scalars(select(Unit).where(Unit.unit_number == "201")).one()
    asset = db.scalars(select(Asset).where(Asset.unit_id == unit.id, Asset.name.like("Split system%"))).first()
    wo = services.create_work_order(db, {
        "where": f"unit:{unit.id}", "classification_id": services.get_lookup(db, "classification", "Other").id,
        "priority": "Low", "title": "Blue widget leak", "assignments": [],
    }, people["admin"])
    db.commit()
    page = client.get("/search?q=Unit 201")
    assert page.status_code == 200 and b"Units" in page.data
    assert b"Unit 201" in page.data
    assert client.get("/search?q=widget").data.count(f"{wo.number}".encode()) >= 1
    assert asset.name.encode() in client.get("/search?q=split").data


def test_search_respects_visibility_and_roles(app, db, people):
    from app import services
    from app.models import Unit
    client = app.test_client()
    unit = db.scalars(select(Unit).where(Unit.unit_number == "202")).one()
    hidden = services.create_work_order(db, {
        "where": f"unit:{unit.id}", "classification_id": services.get_lookup(db, "classification", "Other").id,
        "priority": "Low", "title": "Private zebra job", "assignments": [("user", people["maint"].id)],
    }, people["admin"])
    db.commit()
    login_as(client, people["hvac"])
    assert b"Private zebra job" not in client.get("/search?q=zebra").data
    assert b"Vendors" not in client.get("/search?q=unit").data
    assert b"People" not in client.get("/search?q=administrator").data
    login_as(client, people["admin"])
    assert b"People" in client.get("/search?q=administrator").data
    assert hidden.number.encode() in client.get(f"/search?q={hidden.number}").data


def test_search_needs_two_characters(app, db, people):
    client = app.test_client()
    login_as(client, people["admin"])
    assert b"at least two characters" in client.get("/search?q=a").data


def test_locations_page_shows_tree_with_clickable_levels(app, db, people):
    client = app.test_client()
    login_as(client, people["admin"])
    page = client.get("/locations")
    assert b"/units/" in page.data and b"Unit 201" in page.data
    menu = client.get("/").data
    assert b"sidenav" in menu and b"Locations" in menu and b'class="tree"' in menu  # the side menu shows the location tree


def test_browse_list_view_at_every_level(app, db, people):
    from app.models import Building, Floor, Location, Property, Unit
    client = app.test_client()
    login_as(client, people["admin"])
    prop = db.scalars(select(Property)).first()
    building = db.scalars(select(Building)).first()
    floor = db.scalars(select(Floor).where(Floor.level == 1)).one()
    unit_floor = db.scalars(select(Floor).where(Floor.level == 2)).one()
    unit = db.scalars(select(Unit).where(Unit.unit_number == "201")).one()
    mailroom = db.scalars(select(Location).where(Location.name == "Mailroom")).one()
    for kind, rid in (("property", prop.id), ("building", building.id), ("floor", floor.id),
                      ("unit", unit.id), ("location", mailroom.id)):
        page = client.get(f"/browse/{kind}/{rid}")
        assert page.status_code == 200, kind
        assert b"Equipment below this point" in page.data
    # Unit 201 is on Floor 2; the Mailroom is a common room on Floor 1.
    assert b"Unit 201" in client.get(f"/browse/floor/{unit_floor.id}").data
    assert b"Mailroom" in client.get(f"/browse/floor/{floor.id}").data
    assert b"Split system (Unit 201)" in client.get(f"/browse/floor/{unit_floor.id}").data or \
        b"Split system" in client.get(f"/browse/floor/{unit_floor.id}").data


def test_browse_rolls_up_work_orders_to_parent_levels(app, db, people):
    from app import services
    from app.models import Floor, Unit
    client = app.test_client()
    login_as(client, people["admin"])
    unit = db.scalars(select(Unit).where(Unit.unit_number == "205")).one()
    wo = services.create_work_order(db, {
        "where": f"unit:{unit.id}", "classification_id": services.get_lookup(db, "classification", "Other").id,
        "priority": "Low", "title": "Rollup check widget", "assignments": [],
    }, people["admin"])
    db.commit()
    floor = db.get(Floor, unit.floor_id)
    assert wo.number.encode() in client.get(f"/browse/floor/{floor.id}").data


def test_browse_hides_properties_outside_access(app, db, people):
    from app.models import Property
    client = app.test_client()
    prop = db.scalars(select(Property)).first()
    login_as(client, people["viewer"])
    assert client.get(f"/browse/property/{prop.id}").status_code == 200
    other = Property(name="Other Property", address="1 Test St, Philadelphia, PA 19103", active=True)
    db.add(other)
    db.commit()
    assert client.get(f"/browse/property/{other.id}").status_code == 404
    assert client.get("/browse/nonsense/abc").status_code == 404
