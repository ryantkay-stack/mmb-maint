"""PM schedules: next run date changed inline and in bulk, and a search box on the list."""
import datetime as dt

from sqlalchemy import select

from app.models import PMSchedule, Unit
from tests.test_multi_property import ranstead
from tests.test_routes import login_as


def _unit(db, number=None):
    query = select(Unit).where(Unit.property_id == ranstead(db).id)
    if number:
        query = query.where(Unit.unit_number == number)
    return db.scalars(query).first()


def _schedule(db, name, unit=None):
    prop = ranstead(db)
    s = PMSchedule(property_id=prop.id, name=name, next_due_date=dt.date(2026, 11, 1),
                   interval_count=3, interval_unit="months", priority="Normal", active=True,
                   unit_id=unit.id if unit else None)
    db.add(s)
    db.commit()
    return s


def test_next_run_changes_inline(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    s = _schedule(db, "Replace HVAC filter")
    client.post("/pm/bulk", data={"rows": [s.id], f"inline_due_{s.id}": "2026-12-15"})
    db.expire_all()
    assert db.get(PMSchedule, s.id).next_due_date == dt.date(2026, 12, 15)


def test_next_run_changes_in_bulk_for_ticked_rows_only(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    a = _schedule(db, "Replace filter A")
    b = _schedule(db, "Replace filter B")
    client.post("/pm/bulk", data={"rows": [a.id, b.id], "ids": [a.id], "bulk_due": "2027-01-05"})
    db.expire_all()
    assert db.get(PMSchedule, a.id).next_due_date == dt.date(2027, 1, 5)
    assert db.get(PMSchedule, b.id).next_due_date == dt.date(2026, 11, 1)


def test_bad_next_run_date_is_refused_and_others_still_save(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    a = _schedule(db, "Bad date row")
    b = _schedule(db, "Good row")
    response = client.post("/pm/bulk", data={
        "rows": [a.id, b.id], f"inline_due_{a.id}": "not a date", f"inline_due_{b.id}": "2026-12-01",
    }, follow_redirects=True)
    assert "Enter the next run date as a date." in response.get_data(as_text=True)
    db.expire_all()
    assert db.get(PMSchedule, a.id).next_due_date == dt.date(2026, 11, 1)
    assert db.get(PMSchedule, b.id).next_due_date == dt.date(2026, 12, 1)


def test_list_shows_date_inputs_for_editors(app, db, people):
    _schedule(db, "Replace HVAC filter")
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/pm").get_data(as_text=True)
    assert 'name="inline_due_' in page
    assert 'name="bulk_due"' in page


def test_search_matches_name_unit_and_excludes_the_rest(app, db, people):
    unit = _unit(db)
    _schedule(db, "Replace HVAC filter")
    _schedule(db, "Test boiler flush", unit=unit)
    _schedule(db, "Lobby light check")
    client = app.test_client()
    login_as(client, people["manager"])

    by_name = client.get("/pm?q=hvac filter").get_data(as_text=True)
    assert "Replace HVAC filter" in by_name
    assert "Lobby light check" not in by_name

    by_unit = client.get(f"/pm?q={unit.unit_number}").get_data(as_text=True)
    assert "Test boiler flush" in by_unit
    assert "Lobby light check" not in by_unit


def test_search_keeps_its_text_through_sorting_and_clears(app, db, people):
    _schedule(db, "Replace HVAC filter")
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/pm?q=filter").get_data(as_text=True)
    assert 'value="filter"' in page
    assert "sort=name" in page and "q=filter" in page  # sort links keep the search
    assert "Clear search" in page
    assert "Clear search" not in client.get("/pm").get_data(as_text=True)


def test_viewer_cannot_change_next_run(app, db, people):
    client = app.test_client()
    login_as(client, people["viewer"])
    s = _schedule(db, "Viewer row")
    page = client.get("/pm").get_data(as_text=True)
    assert 'name="inline_due_' not in page
    assert client.post("/pm/bulk", data={"rows": [s.id], "ids": [s.id], "bulk_due": "2027-02-01"}).status_code == 403
