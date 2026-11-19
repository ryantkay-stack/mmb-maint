"""CSV import: checking files, saving rows, updating existing records, and the import pages."""
import io

import pytest

from app import importer as imp
from app.models import InventoryItem, Property, Vendor
from tests.test_routes import login_as


@pytest.fixture
def prop(db):
    return db.query(Property).filter(Property.active.is_(True)).order_by(Property.name).first()


def _upload(client, kind, prop_id, raw, name="file.csv"):
    return client.post("/import/check", data={
        "kind": kind, "property_id": prop_id,
        "file": (io.BytesIO(raw), name),
    }, content_type="multipart/form-data")


# ---- The checker -------------------------------------------------------------------------------

def test_every_column_has_a_plain_language_guide():
    for kind, spec in imp.SPECS.items():
        for col in spec["required"] + spec["optional"]:
            assert col == "id" or col in imp.COLUMN_GUIDE[kind], f"{kind}.{col} has no guide text"


def test_vendor_and_part_templates_check_clean(db, prop):
    for kind in ("vendors", "parts"):
        report = imp.check(db, kind, prop.id, imp.template_path(kind).read_bytes())
        assert report.ok, [(r.line, r.problems) for r in report.rows if r.problems]
        assert report.counts()["create"] == len(report.rows)


def test_asset_template_reports_only_place_problems_not_type_problems(db, prop):
    report = imp.check(db, "assets", prop.id, imp.template_path("assets").read_bytes())
    messages = [p for r in report.rows for p in r.problems]
    assert not any("not on the list of asset types" in m for m in messages)


def test_missing_required_column_stops_the_check(db, prop):
    raw = b"company,contact_name\nRiverside,Dana\n"
    report = imp.check(db, "vendors", prop.id, raw)
    assert report.file_problems and not report.rows
    assert not report.ok


def test_unknown_columns_are_warned_not_fatal(db, prop):
    raw = b"company_name,favourite_colour\nRiverside Plumbing,blue\n"
    report = imp.check(db, "vendors", prop.id, raw)
    assert any("will be skipped" in w for w in report.warnings)
    assert not report.file_problems
    assert report.ok


def test_bad_values_are_reported_by_line_with_plain_words(db, prop):
    raw = b"company_name,w9_on_file,license_expires\nRiverside,maybe,31st June\n"
    report = imp.check(db, "vendors", prop.id, raw)
    row = report.rows[0]
    assert row.action == "error" and row.line == 2
    text = " ".join(row.problems)
    assert "w9_on_file" in text and "yes or no" in text
    assert "license_expires" in text and "2026-12-31" in text


def test_dates_accept_both_common_formats(db, prop):
    raw = b"company_name,license_expires\nA,2027-06-30\nB,6/30/2027\n"
    report = imp.check(db, "vendors", prop.id, raw)
    assert report.ok
    assert [r.values["license_expires"].isoformat() for r in report.rows] == ["2027-06-30", "2027-06-30"]


def test_repeated_rows_in_one_file_are_errors(db, prop):
    raw = b"company_name\nRiverside\nriverside\n"
    report = imp.check(db, "vendors", prop.id, raw)
    assert report.rows[1].action == "error"
    assert any("repeats" in p for p in report.rows[1].problems)


def test_empty_file_is_refused(db, prop):
    report = imp.check(db, "vendors", prop.id, b"")
    assert report.file_problems and not report.rows


def test_non_text_file_is_refused(db, prop):
    report = imp.check(db, "vendors", prop.id, b"\xff\xfe\x00\x00binary")
    assert report.file_problems and "CSV" in report.file_problems[0]


# ---- Saving -----------------------------------------------------------------------------------

def test_import_creates_then_updates_without_duplicates(db, prop):
    raw = imp.template_path("vendors").read_bytes()
    first = imp.check(db, "vendors", prop.id, raw)
    counts = imp.apply(db, first)
    assert counts == {"create": 3, "update": 0}
    assert db.query(Vendor).filter(Vendor.company_name == "Riverside Plumbing Co.").count() == 1

    again = imp.check(db, "vendors", prop.id, raw)
    assert again.counts() == {"create": 0, "update": 3, "error": 0}
    counts = imp.apply(db, again)
    assert counts == {"create": 0, "update": 3}
    assert db.query(Vendor).count() == 3 + db.query(Vendor).filter(Vendor.company_name.notin_(
        ["Riverside Plumbing Co.", "Keystone Elevator Service", "Delaware Valley HVAC"])).count()


def test_blank_cells_do_not_erase_existing_data(db, prop):
    imp.apply(db, imp.check(db, "vendors", prop.id, b"company_name,phone\nKeeper Co,215-555-0100\n"))
    imp.apply(db, imp.check(db, "vendors", prop.id, b"company_name,phone\nKeeper Co,\n"))
    assert db.query(Vendor).filter(Vendor.company_name == "Keeper Co").one().phone == "215-555-0100"


def test_apply_refuses_a_file_with_problems(db, prop):
    report = imp.check(db, "vendors", prop.id, b"company_name,w9_on_file\nBad Co,maybe\n")
    before = db.query(Vendor).count()
    with pytest.raises(ValueError):
        imp.apply(db, report)
    assert db.query(Vendor).count() == before


def test_parts_match_by_part_number(db, prop):
    raw = b"name,item_number,minimum_quantity\nFilter A,FLT-1,5\n"
    imp.apply(db, imp.check(db, "parts", prop.id, raw))
    imp.apply(db, imp.check(db, "parts", prop.id, b"name,item_number,minimum_quantity\nFilter renamed,flt-1,8\n"))
    rows = db.query(InventoryItem).filter(InventoryItem.item_number.ilike("FLT-1")).all()
    assert len(rows) == 1 and rows[0].name == "Filter renamed" and rows[0].minimum_quantity == 8


def test_summary_sentence_is_plain(db, prop):
    report = imp.check(db, "vendors", prop.id, b"company_name,w9_on_file\nGood Co,yes\nBad Co,maybe\n")
    assert imp.summary_sentence(report) == "1 new, 1 to fix. Nothing will be saved until every row is fixed."


# ---- Pages and access ---------------------------------------------------------------------------

def test_manager_can_open_the_import_pages(app, people):
    client = app.test_client()
    login_as(client, people["manager"])
    assert client.get("/import/").status_code == 200
    for kind in imp.SPECS:
        assert client.get(f"/import/guide/{kind}").status_code == 200


def test_guide_page_shows_plain_column_names(app, people):
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/import/guide/vendors").get_data(as_text=True)
    assert "Company name" in page and "Riverside Plumbing Co." in page


def test_template_download_is_a_csv_with_the_right_header(app, people):
    client = app.test_client()
    login_as(client, people["manager"])
    response = client.get("/import/template/vendors.csv")
    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert "attachment" in response.headers["Content-Disposition"]
    assert response.get_data(as_text=True).splitlines()[0].startswith("company_name,")


def test_viewers_and_technicians_cannot_import(app, people):
    for who in ("viewer", "hvac"):
        client = app.test_client()
        login_as(client, people[who])
        assert client.get("/import/").status_code == 403
        assert client.get("/import/template/vendors.csv").status_code == 403


def test_unknown_import_type_is_not_found(app, people):
    client = app.test_client()
    login_as(client, people["manager"])
    assert client.get("/import/guide/unicorns").status_code == 404


def test_upload_check_then_import_round_trip(app, people, db, prop):
    client = app.test_client()
    login_as(client, people["manager"])
    raw = imp.template_path("parts").read_bytes()
    before = db.query(InventoryItem).filter(InventoryItem.property_id == prop.id).count()
    page = _upload(client, "parts", prop.id, raw).get_data(as_text=True)
    assert "Nothing has been saved yet" in page
    token = page.split('name="token" value="')[1].split('"')[0]
    response = client.post("/import/apply", data={"kind": "parts", "property_id": prop.id, "token": token})
    assert response.status_code == 302
    db.expire_all()
    assert db.query(InventoryItem).filter(InventoryItem.property_id == prop.id).count() == before + 3


def test_upload_rejects_non_csv_files(app, people, prop):
    client = app.test_client()
    login_as(client, people["manager"])
    response = client.post("/import/check", data={
        "kind": "vendors", "property_id": prop.id, "file": (io.BytesIO(b"x"), "notes.txt"),
    }, content_type="multipart/form-data", follow_redirects=True)
    assert b"not a CSV" in response.data


def test_apply_with_a_made_up_token_is_refused(app, people, prop):
    client = app.test_client()
    login_as(client, people["manager"])
    response = client.post("/import/apply", data={
        "kind": "vendors", "property_id": prop.id, "token": "../../etc/passwd",
    }, follow_redirects=True)
    assert b"expired" in response.data
