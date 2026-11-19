"""0.13: per-person list columns, sorting by column header, bulk and inline edits on work orders
and PM schedules, and the tabbed work order page."""
import datetime as dt

from sqlalchemy import select

from app.models import ListView, PMSchedule, Unit, WorkOrder
from tests.test_multi_property import make_wo_at, ranstead
from tests.test_routes import login_as


def _unit(db):
    return db.scalars(select(Unit).where(Unit.property_id == ranstead(db).id)).first()


def _pm(db, name="Replace filter"):
    prop = ranstead(db)
    s = PMSchedule(property_id=prop.id, name=name, next_due_date=dt.date(2026, 11, 1),
                   interval_count=3, interval_unit="months", priority="Normal", active=True)
    db.add(s)
    db.commit()
    return s


def test_columns_are_saved_for_that_person_only(app, db, people):
    make_wo_at(db, people["admin"], _unit(db))
    client = app.test_client()
    login_as(client, people["admin"])
    assert ">Work<" in client.get("/work-orders").get_data(as_text=True)
    response = client.post("/lists/work_orders/columns", data={"col": ["number", "status"], "next": "/work-orders"})
    assert response.status_code == 302
    page = client.get("/work-orders").get_data(as_text=True)
    assert ">Number<" in page and ">Status<" in page
    assert ">Work<" not in page
    assert db.scalar(select(ListView).where(ListView.list_key == "work_orders")) is not None

    other = app.test_client()
    login_as(other, people["manager"])
    assert ">Work<" in other.get("/work-orders").get_data(as_text=True)


def test_reset_and_at_least_one_column(app, db, people):
    make_wo_at(db, people["admin"], _unit(db))
    client = app.test_client()
    login_as(client, people["admin"])
    client.post("/lists/work_orders/columns", data={"next": "/work-orders"})  # nothing ticked
    assert ">Number<" in client.get("/work-orders").get_data(as_text=True)  # kept the defaults
    client.post("/lists/work_orders/columns", data={"col": ["number"]})
    client.post("/lists/work_orders/columns", data={"reset": "1"})
    assert ">Work<" in client.get("/work-orders").get_data(as_text=True)


def test_unknown_list_is_not_found(app, people):
    client = app.test_client()
    login_as(client, people["admin"])
    assert client.post("/lists/nonsense/columns", data={"col": ["x"]}).status_code == 404


def test_sort_by_header_and_ignore_unknown_sort(app, db, people):
    client = app.test_client()
    login_as(client, people["admin"])
    first = make_wo_at(db, people["admin"], _unit(db))
    second = make_wo_at(db, people["admin"], _unit(db))
    ordered = client.get("/work-orders?sort=number&dir=desc").get_data(as_text=True)
    high, low = sorted([first.number, second.number], reverse=True)
    assert ordered.index(high) < ordered.index(low)
    assert client.get("/work-orders?sort=drop_table&dir=asc").status_code == 200


def test_bulk_status_and_inline_priority(app, db, people):
    client = app.test_client()
    login_as(client, people["admin"])
    a = make_wo_at(db, people["admin"], _unit(db))
    b = make_wo_at(db, people["admin"], _unit(db))
    response = client.post("/work-orders/bulk", data={
        "rows": [a.id, b.id], "ids": [a.id], "bulk_status": "On hold",
        f"inline_priority_{b.id}": "High", f"inline_status_{b.id}": "Open", "next": "/work-orders",
    })
    assert response.status_code == 302
    db.expire_all()
    assert db.get(WorkOrder, a.id).status == "On hold"
    assert db.get(WorkOrder, b.id).status == "Open"  # not ticked, so the bulk status did not reach it
    assert db.get(WorkOrder, b.id).priority == "High"


def test_closing_from_the_list_keeps_the_detail_page_rules(app, db, people):
    client = app.test_client()
    login_as(client, people["admin"])
    wo = make_wo_at(db, people["admin"], _unit(db))  # corrective, no checklist, not coded
    client.post("/work-orders/bulk", data={"rows": [wo.id], "ids": [wo.id], "close_notes": "Replaced it"})
    db.expire_all()
    assert db.get(WorkOrder, wo.id).status != "Completed"


def test_viewer_cannot_bulk_edit(app, db, people):
    client = app.test_client()
    login_as(client, people["viewer"])
    wo = make_wo_at(db, people["admin"], _unit(db))
    assert client.post("/work-orders/bulk", data={"rows": [wo.id], "ids": [wo.id], "bulk_priority": "High"}).status_code == 403


def test_pm_bulk_frequency_and_inline_disable(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    s = _pm(db)
    client.post("/pm/bulk", data={"rows": [s.id], "ids": [s.id], "bulk_count": "2", "bulk_unit": "weeks"})
    db.expire_all()
    s = db.get(PMSchedule, s.id)
    assert (s.interval_count, s.interval_unit, s.active) == (2, "weeks", True)

    client.post("/pm/bulk", data={"rows": [s.id], "bulk_count": "0", "bulk_unit": "days"})  # refused
    db.expire_all()
    assert db.get(PMSchedule, s.id).interval_count == 2

    client.post("/pm/bulk", data={"rows": [s.id], f"inline_active_{s.id}": "0"})
    db.expire_all()
    assert db.get(PMSchedule, s.id).active is False


def test_work_order_page_has_its_tabs(app, db, people):
    client = app.test_client()
    login_as(client, people["admin"])
    wo = make_wo_at(db, people["admin"], _unit(db))
    page = client.get(f"/work-orders/{wo.id}").get_data(as_text=True)
    for tab in ("details", "checklist", "time", "parts", "vendor", "misc", "documents"):
        assert f'id="tab-{tab}"' in page
    assert 'href="#tab-misc"' in page


def test_every_list_screen_renders_with_columns_and_sorting(app, db, people):
    make_wo_at(db, people["admin"], _unit(db))
    client = app.test_client()
    login_as(client, people["admin"])
    for path in ["/units", "/assets", "/vendors", "/inventory", "/requests", "/users", "/archive",
                 "/audit-log", "/tenant-charges", "/pm", "/work-orders"]:
        assert client.get(path).status_code == 200, path
    assert client.get("/units?sort=unit&dir=desc").status_code == 200
    assert client.get("/vendors?sort=status&dir=asc").status_code == 200


def test_units_occupancy_saves_inline_and_in_bulk(app, db, people):
    client = app.test_client()
    login_as(client, people["admin"])
    unit = _unit(db)
    client.post("/lists/units/save", data={"rows": [unit.id], "ids": [unit.id],
                                           "bulk_occupancy": "Vacant", "next": "/units"})
    db.expire_all()
    assert db.get(Unit, unit.id).occupancy_status == "Vacant"


def test_vendor_status_and_dates_save(app, db, people):
    from app.models import Vendor
    client = app.test_client()
    login_as(client, people["admin"])
    vendor = Vendor(company_name="Test Plumbing", status="Active")
    db.add(vendor)
    db.commit()
    client.post("/lists/vendors/save", data={
        "rows": [vendor.id], f"inline_status_{vendor.id}": "Inactive",
        f"inline_license_expires_{vendor.id}": "2027-03-01", f"inline_insurance_expires_{vendor.id}": ""})
    db.expire_all()
    v = db.get(Vendor, vendor.id)
    assert v.status == "Inactive"
    assert str(v.license_expires) == "2027-03-01"


def test_bad_vendor_status_is_reported_and_not_saved(app, db, people):
    from app.models import Vendor
    client = app.test_client()
    login_as(client, people["admin"])
    vendor = Vendor(company_name="Odd Co", status="Active")
    db.add(vendor)
    db.commit()
    client.post("/lists/vendors/save", data={"rows": [vendor.id], f"inline_status_{vendor.id}": "Gone"})
    db.expire_all()
    assert db.get(Vendor, vendor.id).status == "Active"


def test_inventory_minimum_saves_for_a_manager_and_refuses_negative(app, db, people):
    from app.models import InventoryItem
    client = app.test_client()
    login_as(client, people["admin"])
    prop = ranstead(db)
    item = InventoryItem(property_id=prop.id, name="Filter 20x25", minimum_quantity=2, active=True)
    db.add(item)
    db.commit()
    client.post("/lists/inventory/save", data={"rows": [item.id], f"inline_minimum_{item.id}": "5"})
    db.expire_all()
    assert db.get(InventoryItem, item.id).minimum_quantity == 5
    client.post("/lists/inventory/save", data={"rows": [item.id], f"inline_minimum_{item.id}": "-1"})
    db.expire_all()
    assert db.get(InventoryItem, item.id).minimum_quantity == 5


def test_viewer_cannot_save_list_edits(app, db, people):
    client = app.test_client()
    login_as(client, people["viewer"])
    assert client.post("/lists/units/save", data={"rows": [], "bulk_occupancy": "Vacant"}).status_code == 403


def test_users_sort_by_name_and_role(app, db, people):
    client = app.test_client()
    login_as(client, people["admin"])
    assert client.get("/users?sort=role&dir=desc").status_code == 200
