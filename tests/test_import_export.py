"""Export current records, edit them in a spreadsheet, and import them again by record ID."""
import csv
import datetime as dt
import io

import pytest
from openpyxl import load_workbook

from app import importer as imp
from app.models import Asset, InventoryItem, Property, Vendor
from tests.test_routes import login_as


@pytest.fixture
def prop(db):
    return db.query(Property).filter(Property.active.is_(True)).order_by(Property.name).first()


@pytest.fixture
def parts_loaded(db, prop):
    """The demo property has no parts, so load the parts template first."""
    imp.apply(db, imp.check(db, "parts", prop.id, imp.template_path("parts").read_bytes()))
    return prop


@pytest.fixture
def serial_assets(db, prop):
    """Give the first two assets serial numbers, so there is something to clear."""
    assets = db.query(Asset).filter(Asset.property_id == prop.id).order_by(Asset.name).limit(2).all()
    for n, asset in enumerate(assets, start=1):
        asset.serial_number = f"SN-TEST-{n}"
    db.commit()
    return assets


def _csv_rows(raw: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))


def _write_csv(headers, rows) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(headers)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")


# ---- Export -----------------------------------------------------------------------------------

def test_export_puts_the_record_id_first_and_covers_every_record(db, prop):
    headers, rows = imp.export_table(db, "assets", prop.id)
    assert headers[0] == "id"
    expected = db.query(Asset).filter(Asset.property_id == prop.id).count()
    assert len(rows) == expected > 0
    assert all(row[0] for row in rows)


def test_exported_headers_match_the_template_after_id(db, prop):
    for kind in imp.SPECS:
        headers, _ = imp.export_table(db, kind, prop.id)
        assert headers[1:] == imp._template_headers(kind)


def test_csv_export_round_trip_marks_every_row_as_an_update(db, prop):
    headers, rows = imp.export_table(db, "assets", prop.id)
    report = imp.check(db, "assets", prop.id, imp.build_csv(headers, rows))
    assert report.counts() == {"create": 0, "update": len(rows), "error": 0}


def test_excel_export_round_trip_marks_every_row_as_an_update(db, prop):
    headers, rows = imp.export_table(db, "pm_schedules", prop.id)
    report = imp.check(db, "pm_schedules", prop.id, imp.build_xlsx("pm_schedules", headers, rows))
    assert report.counts() == {"create": 0, "update": len(rows), "error": 0}


def test_excel_workbook_has_records_and_a_how_to_sheet(db, prop):
    headers, rows = imp.export_table(db, "parts", prop.id)
    book = load_workbook(io.BytesIO(imp.build_xlsx("parts", headers, rows)))
    assert book.sheetnames[0] == "Records"
    assert "How to fill this in" in book.sheetnames
    assert [c.value for c in book["Records"][1]][0] == "id"


# ---- Re-importing by ID ----------------------------------------------------------------------

def test_renaming_a_record_by_id_updates_it_instead_of_adding_one(db, prop):
    headers, rows = imp.export_table(db, "assets", prop.id)
    before = db.query(Asset).filter(Asset.property_id == prop.id).count()
    edited = [list(r) for r in rows]
    edited[0][headers.index("name")] = "Renamed by spreadsheet"
    report = imp.check(db, "assets", prop.id, imp.build_csv(headers, edited))
    assert report.ok and report.rows[0].existing_id == rows[0][0]
    imp.apply(db, report)
    db.expire_all()
    assert db.get(Asset, rows[0][0]).name == "Renamed by spreadsheet"
    assert db.query(Asset).filter(Asset.property_id == prop.id).count() == before


def test_an_id_that_is_not_in_this_property_is_refused(db, prop):
    raw = _write_csv(["id", "company_name"], [["00000000-0000-4000-8000-000000000000", "Ghost Co"]])
    report = imp.check(db, "vendors", prop.id, raw)
    assert report.rows[0].action == "error"
    assert "does not belong to a record in this property" in " ".join(report.rows[0].problems)


def test_blank_id_adds_a_new_record(db, prop):
    before = db.query(InventoryItem).filter(InventoryItem.property_id == prop.id).count()
    report = imp.check(db, "parts", prop.id, _write_csv(["id", "name"], [["", "Brand new part"]]))
    assert report.counts()["create"] == 1
    imp.apply(db, report)
    assert db.query(InventoryItem).filter(InventoryItem.property_id == prop.id).count() == before + 1


def test_same_id_twice_in_one_file_is_an_error(db, parts_loaded):
    prop = parts_loaded
    headers, rows = imp.export_table(db, "parts", prop.id)
    doubled = [rows[0], rows[0]]
    report = imp.check(db, "parts", prop.id, imp.build_csv(headers, doubled))
    assert report.rows[1].action == "error"


# ---- Clearing and keeping values --------------------------------------------------------------

def test_clear_text_empties_a_field_and_a_blank_cell_keeps_it(db, prop, serial_assets):
    headers, rows = imp.export_table(db, "assets", prop.id)
    serial_col = headers.index("serial_number")
    with_serial = [r for r in rows if r[serial_col]]
    assert len(with_serial) >= 2
    first, second = with_serial[0], with_serial[1]
    edited = [list(first), list(second)]
    edited[0][serial_col] = "[clear]"
    edited[1][serial_col] = ""
    report = imp.check(db, "assets", prop.id, imp.build_csv(headers, edited))
    assert report.ok
    imp.apply(db, report)
    db.expire_all()
    assert db.get(Asset, first[0]).serial_number is None
    assert db.get(Asset, second[0]).serial_number == second[serial_col]


def test_clear_on_a_required_field_is_refused(db, parts_loaded):
    prop = parts_loaded
    headers, rows = imp.export_table(db, "parts", prop.id)
    edited = [list(rows[0])]
    edited[0][headers.index("name")] = "[clear]"
    report = imp.check(db, "parts", prop.id, imp.build_csv(headers, edited))
    assert report.rows[0].action == "error"


def test_vendor_export_lists_only_this_propertys_vendors(db, prop):
    imp.apply(db, imp.check(db, "vendors", prop.id, imp.template_path("vendors").read_bytes()))
    headers, rows = imp.export_table(db, "vendors", prop.id)
    names = {r[headers.index("company_name")] for r in rows}
    assert {"Riverside Plumbing Co.", "Keystone Elevator Service", "Delaware Valley HVAC"} <= names
    assert len(rows) == db.query(Vendor).filter(Vendor.properties.any(Property.id == prop.id)).count()


# ---- Pages and access -------------------------------------------------------------------------

def test_export_download_is_csv_or_excel_with_a_clear_filename(app, people, prop):
    client = app.test_client()
    login_as(client, people["manager"])
    csv_response = client.get(f"/import/export/assets?property_id={prop.id}&fmt=csv")
    assert csv_response.status_code == 200
    assert csv_response.mimetype == "text/csv"
    assert 'filename="assets-' in csv_response.headers["Content-Disposition"]
    assert csv_response.get_data(as_text=True).lstrip("\ufeff").splitlines()[0].startswith("id,name,")
    xlsx_response = client.get(f"/import/export/assets?property_id={prop.id}&fmt=xlsx")
    assert xlsx_response.status_code == 200
    assert xlsx_response.mimetype == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert xlsx_response.data[:2] == b"PK"


def test_viewers_and_technicians_cannot_export(app, people, prop):
    for who in ("viewer", "hvac"):
        client = app.test_client()
        login_as(client, people[who])
        assert client.get(f"/import/export/assets?property_id={prop.id}").status_code == 403


def test_export_for_an_unknown_property_is_not_found(app, people):
    client = app.test_client()
    login_as(client, people["manager"])
    assert client.get("/import/export/assets?property_id=nope").status_code == 404


def test_excel_upload_round_trip_through_the_pages(app, people, db, parts_loaded):
    prop = parts_loaded
    client = app.test_client()
    login_as(client, people["manager"])
    headers, rows = imp.export_table(db, "parts", prop.id)
    raw = imp.build_xlsx("parts", headers, rows)
    response = client.post("/import/check", data={
        "kind": "parts", "property_id": prop.id, "file": (io.BytesIO(raw), "parts.xlsx"),
    }, content_type="multipart/form-data")
    page = response.get_data(as_text=True)
    assert response.status_code == 200 and "Nothing has been saved yet" in page
    assert "update" in page.lower()
