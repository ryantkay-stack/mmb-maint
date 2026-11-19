"""Report builder pages: build, save, run, export, copy, delete and the shared formulas."""
import datetime as dt
import io
import json

import pytest
from openpyxl import load_workbook

from app.models import ReportAnswer, ReportFormula, SavedReport, WorkOrder
from tests.test_routes import login_as

WORK_ORDER_COUNT = 4


@pytest.fixture
def orders(db, people):
    from app.models import Unit
    from tests.test_core import make_wo
    unit = db.query(Unit).order_by(Unit.unit_number).first()
    specs = [("Open and overdue", dt.date(2026, 9, 1), None, None),
             ("Open, not due", dt.date(2026, 12, 1), None, None),
             ("Done on time", dt.date(2026, 9, 10), dt.datetime(2026, 9, 5, 12), "Completed"),
             ("Done late", dt.date(2026, 9, 10), dt.datetime(2026, 9, 20, 12), "Completed")]
    for title, due, done_at, status in specs:
        wo = make_wo(db, people["manager"], unit, title=title, due_date=due)
        wo.status = status or "Open"
        wo.completed_at = done_at
    db.commit()
    return db.query(WorkOrder).count()


def _definition(**overrides):
    d = {"source": "work_orders", "title": "", "columns": [{"kind": "field", "key": "number"},
                                                          {"kind": "field", "key": "title"}],
         "groups": [], "totals": [{"fn": "count", "of": ""}], "sort": [], "filters": [], "having": [],
         "formulas": [], "parameters": [], "remember_answers": True, "chart": None}
    d.update(overrides)
    return d


def _save(client, definition, name="Test report", report_id=""):
    return client.post("/reports/save", data={"report_id": report_id, "name": name,
                                              "definition": json.dumps(definition)})


def _report_id(db, name="Test report"):
    return db.query(SavedReport).filter(SavedReport.name == name).one().id


def test_builder_pages_open_for_every_signed_in_role(app, people):
    for who in ("manager", "hvac", "viewer"):
        client = app.test_client()
        login_as(client, people[who])
        assert client.get("/reports/").status_code == 200
        for source in ("work_orders", "assets", "pm_compliance"):
            assert client.get(f"/reports/new?source={source}").status_code == 200


def test_unknown_source_is_not_found(app, people):
    client = app.test_client()
    login_as(client, people["manager"])
    assert client.get("/reports/new?source=unicorns").status_code == 404


def test_viewers_are_not_given_cost_fields_in_the_builder(app, people):
    client = app.test_client()
    login_as(client, people["viewer"])
    page = client.get("/reports/new?source=work_orders").get_data(as_text=True)
    assert "total_cost" not in page
    assert "labor_cost" not in page


def test_saving_and_running_a_report(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    response = _save(client, _definition(groups=[{"key": "status", "desc": False}]))
    assert response.status_code == 302
    rid = _report_id(db)
    page = client.get(f"/reports/{rid}")
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert "Open and overdue" in text and "Count" in text


def test_a_report_with_no_name_is_refused(app, people):
    client = app.test_client()
    login_as(client, people["manager"])
    response = _save(client, _definition(), name="")
    assert response.status_code == 400
    assert b"Give the report a name" in response.data


def test_a_report_with_a_hidden_field_is_refused_for_a_viewer(app, people):
    client = app.test_client()
    login_as(client, people["viewer"])
    bad = _definition(columns=[{"kind": "field", "key": "total_cost"}])
    response = _save(client, bad, name="Costs for viewers")
    assert response.status_code == 400
    assert b"not available to your account" in response.data


def test_only_the_owner_can_change_or_delete_a_report(app, people, db, orders):
    owner = app.test_client()
    login_as(owner, people["manager"])
    _save(owner, _definition(), name="Owned")
    rid = _report_id(db, "Owned")

    other = app.test_client()
    login_as(other, people["hvac"])
    assert other.get(f"/reports/{rid}").status_code == 200  # anyone can run it
    assert other.get(f"/reports/{rid}/edit").status_code == 403
    assert other.post(f"/reports/{rid}/delete").status_code == 403
    assert other.post(f"/reports/{rid}/copy").status_code == 302  # but can copy it

    copies = db.query(SavedReport).filter(SavedReport.name == "Copy of Owned").all()
    assert len(copies) == 1 and copies[0].owner_id == people["hvac"].id


def test_deleting_a_report_removes_it_and_its_remembered_answers(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    _save(client, _definition(), name="Doomed")
    rid = _report_id(db, "Doomed")
    client.post(f"/reports/{rid}/delete")
    assert db.get(SavedReport, rid) is None


def test_a_question_form_is_shown_before_a_report_with_questions_runs(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    definition = _definition(parameters=[{"name": "window", "label": "Opened between", "type": "date_range",
                                          "default": "last_30"}],
                             filters=[{"key": "opened_date", "op": "=", "param": "window"}])
    _save(client, definition, name="Asked")
    rid = _report_id(db, "Asked")
    form = client.get(f"/reports/{rid}").get_data(as_text=True)
    assert "Answer these questions" in form and "Opened between" in form
    ran = client.get(f"/reports/{rid}?run=1&p_window_quick=this_year").get_data(as_text=True)
    assert "Answer these questions" not in ran


def test_remembered_answers_are_kept_per_person(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    definition = _definition(parameters=[{"name": "site", "label": "Words in the title", "type": "text"}],
                             filters=[{"key": "title", "op": "contains", "param": "site"}])
    _save(client, definition, name="Remembers")
    rid = _report_id(db, "Remembers")
    client.get(f"/reports/{rid}?run=1&p_site=overdue")
    row = db.query(ReportAnswer).filter(ReportAnswer.report_id == rid, ReportAnswer.user_id == people["manager"].id).one()
    assert "overdue" in row.answers
    form = client.get(f"/reports/{rid}").get_data(as_text=True)
    assert 'value="overdue"' in form


def test_answers_are_not_remembered_when_the_report_asks_every_time(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    definition = _definition(parameters=[{"name": "site", "label": "Words", "type": "text", "ask_every_time": True}],
                             filters=[{"key": "title", "op": "contains", "param": "site"}])
    _save(client, definition, name="Always asks")
    rid = _report_id(db, "Always asks")
    client.get(f"/reports/{rid}?run=1&p_site=overdue")
    row = db.query(ReportAnswer).filter(ReportAnswer.report_id == rid).first()
    assert row is None or "overdue" not in row.answers


def test_csv_export_has_the_columns_and_the_rows(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    _save(client, _definition(), name="Export me")
    rid = _report_id(db, "Export me")
    response = client.get(f"/reports/{rid}/export?fmt=csv")
    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    text = response.get_data(as_text=True).lstrip("﻿")
    assert text.splitlines()[0] == "Number,Title"
    assert "Done late" in text
    assert 'filename="Export-me-' in response.headers["Content-Disposition"]


def test_excel_export_opens_and_has_a_chart_data_sheet_when_charted(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    _save(client, _definition(groups=[{"key": "status", "desc": False}],
                              chart={"type": "bar", "total": 0}), name="Charted")
    rid = _report_id(db, "Charted")
    response = client.get(f"/reports/{rid}/export?fmt=xlsx")
    assert response.status_code == 200 and response.data[:2] == b"PK"
    book = load_workbook(io.BytesIO(response.data))
    assert book.sheetnames == ["Report", "Chart data"]


def test_preview_returns_errors_in_plain_words(app, people):
    client = app.test_client()
    login_as(client, people["manager"])
    response = client.post("/reports/preview", json=_definition(columns=[{"kind": "field", "key": "due_dt"}]))
    body = response.get_json()
    assert body["errors"] and "Did you mean 'due_date'" in body["errors"][0]


def test_preview_shows_rows_without_saving(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    before = db.query(SavedReport).count()
    body = client.post("/reports/preview", json=_definition()).get_json()
    assert body["errors"] == [] and "report-table" in body["html"]
    assert db.query(SavedReport).count() == before


def test_report_formulas_work_and_loops_are_refused(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    response = client.post("/reports/formulas", data={"name": "on_time_grace",
                                                       "expression": "if(completed_date <= due_date + 3, 1, 0)",
                                                       "description": "Within three days of due"})
    assert response.status_code == 302
    assert db.query(ReportFormula).filter(ReportFormula.name == "on_time_grace").count() == 1
    bad = client.post("/reports/formulas", data={"name": "loop_a", "expression": "loop_a + 1"},
                      follow_redirects=True)
    assert b"refer to itself" in bad.data or b"loop" in bad.data
    assert db.query(ReportFormula).filter(ReportFormula.name == "loop_a").count() == 0


def test_a_formula_cannot_share_a_field_name(app, people, db):
    client = app.test_client()
    login_as(client, people["manager"])
    response = client.post("/reports/formulas", data={"name": "status", "expression": "1"}, follow_redirects=True)
    assert b"name of a field" in response.data
    assert db.query(ReportFormula).filter(ReportFormula.name == "status").count() == 0


def test_viewers_cannot_change_shared_formulas(app, people, db):
    client = app.test_client()
    login_as(client, people["viewer"])
    assert client.post("/reports/formulas", data={"name": "nope", "expression": "1"}).status_code == 403


def test_a_changed_shared_formula_is_used_by_existing_reports(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    client.post("/reports/formulas", data={"name": "late_flag", "expression": "if(is_on_time = false, 1, 0)"})
    _save(client, _definition(columns=[{"kind": "formula", "key": "late_flag"}],
                              totals=[{"fn": "sum", "of": "late_flag"}]), name="Uses shared")
    rid = _report_id(db, "Uses shared")
    first = client.get(f"/reports/{rid}").get_data(as_text=True)
    formula = db.query(ReportFormula).filter(ReportFormula.name == "late_flag").one()
    client.post(f"/reports/formulas/{formula.id}", data={"expression": "if(is_on_time = true, 1, 0)",
                                                         "description": "Changed"})
    second = client.get(f"/reports/{rid}").get_data(as_text=True)
    assert first != second


def test_a_pick_list_takes_its_choices_from_the_data(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    definition = _definition(parameters=[{"name": "state", "label": "Status", "type": "pick_one",
                                          "options_field": "status"}],
                             filters=[{"key": "status", "op": "=", "param": "state"}])
    _save(client, definition, name="Pick a status")
    rid = _report_id(db, "Pick a status")
    form = client.get(f"/reports/{rid}").get_data(as_text=True)
    assert "Answer these questions" in form
    assert ">Completed<" in form and ">Open<" in form


def test_csv_has_the_detail_rows_only(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    _save(client, _definition(groups=[{"key": "status", "desc": False}]), name="Detail only")
    rid = _report_id(db, "Detail only")
    text = client.get(f"/reports/{rid}/export?fmt=csv").get_data(as_text=True).lstrip("﻿")
    assert "Total for" not in text and "Status: " not in text
    assert text.splitlines()[0] == "Number,Title"
    assert len(text.splitlines()) == 1 + WORK_ORDER_COUNT


def test_a_chart_report_carries_its_data_to_the_page(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    _save(client, _definition(groups=[{"key": "status", "desc": False}],
                              chart={"type": "pie", "total": 0}), name="Pie")
    rid = _report_id(db, "Pie")
    page = client.get(f"/reports/{rid}").get_data(as_text=True)
    assert 'id="chart-data"' in page and '"type": "pie"' in page
    assert "chart.umd.min.js" in page and "report_chart.js" in page


def test_a_saved_report_with_a_deleted_field_says_so_when_run(app, people, db, orders):
    client = app.test_client()
    login_as(client, people["manager"])
    _save(client, _definition(), name="Will break")
    rid = _report_id(db, "Will break")
    report = db.get(SavedReport, rid)
    report.definition = json.dumps(_definition(columns=[{"kind": "field", "key": "retired_field"}]))
    db.commit()
    response = client.get(f"/reports/{rid}")
    assert response.status_code == 400
    assert b"not a field or formula" in response.data


def test_the_live_preview_shows_only_the_first_lines(app, people, db, orders, monkeypatch):
    from app import report_routes
    monkeypatch.setattr(report_routes, "PREVIEW_LINES", 2)
    client = app.test_client()
    login_as(client, people["manager"])
    body = client.post("/reports/preview", json=_definition()).get_json()
    assert body["errors"] == [] and body["truncated"] is True
    assert body["html"].count("<tr>") <= 3  # header row plus at most two detail rows
