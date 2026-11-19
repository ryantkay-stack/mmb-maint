import datetime as dt

from sqlalchemy import select

from app import services
from app.models import PMSchedule, Property, run_months_for
from tests.conftest import TODAY


def make_schedule(db, prop_id, **extra):
    data = {
        "property_id": prop_id, "name": "Test PM", "priority": "Normal",
        "interval_unit": "months", "interval_count": 3,
        "next_due_date": TODAY, "active": True,
    }
    data.update(extra)
    schedule = PMSchedule(**data)
    db.add(schedule)
    db.commit()
    return schedule


def any_property_id(db):
    return db.scalars(select(Property).where(Property.active.is_(True))).first().id


def test_next_in_season_moves_forward_to_first_allowed_month():
    spring = frozenset({3, 4, 5})
    assert services.next_in_season(dt.date(2026, 4, 10), spring) == dt.date(2026, 4, 10)
    assert services.next_in_season(dt.date(2026, 1, 15), spring) == dt.date(2026, 3, 1)
    assert services.next_in_season(dt.date(2026, 10, 5), spring) == dt.date(2027, 3, 1)
    winter = frozenset({12, 1, 2})
    assert services.next_in_season(dt.date(2026, 12, 20), winter) == dt.date(2026, 12, 20)
    assert services.next_in_season(dt.date(2026, 4, 1), winter) == dt.date(2026, 12, 1)
    assert services.next_in_season(dt.date(2026, 4, 1), None) == dt.date(2026, 4, 1)


def test_season_helpers_for_presets_and_custom_months():
    assert run_months_for("Year-round", None) is None
    assert run_months_for("Summer", None) == frozenset({6, 7, 8})
    assert run_months_for("Custom", "2,11") == frozenset({2, 11})
    assert run_months_for("Custom", "") is None


def test_out_of_season_schedule_creates_nothing_until_its_season(db):
    prop_id = any_property_id(db)
    schedule = make_schedule(db, prop_id, season="Summer", next_due_date=dt.date(2026, 2, 1))
    created = services.generate_due_pm(db, today=dt.date(2026, 2, 20))
    db.commit()
    assert all(wo.source_pm_schedule_id != schedule.id for wo in created)
    assert schedule.next_due_date == dt.date(2026, 6, 1)

    created = services.generate_due_pm(db, today=dt.date(2026, 6, 3))
    db.commit()
    assert [wo.source_pm_schedule_id for wo in created].count(schedule.id) == 1
    # Jun 1 + 3 months = Sep 1, which is outside summer, so it moves to the next June.
    assert schedule.next_due_date == dt.date(2027, 6, 1)


def test_disabled_schedule_creates_nothing(db):
    prop_id = any_property_id(db)
    schedule = make_schedule(db, prop_id, active=False, next_due_date=dt.date(2026, 1, 1))
    created = services.generate_due_pm(db, today=TODAY)
    db.commit()
    assert all(wo.source_pm_schedule_id != schedule.id for wo in created)
    assert schedule.next_due_date == dt.date(2026, 1, 1)


def test_pm_list_shows_interval_last_and_next_run_and_status(app, db, people):
    prop_id = any_property_id(db)
    make_schedule(db, prop_id, name="Quarterly roof check", season="Winter",
                  next_due_date=dt.date(2026, 12, 1), interval_count=3)
    make_schedule(db, prop_id, name="Paused item", active=False)
    client = app.test_client()
    client.post("/act-as", data={"user_id": people["admin"].id})
    html = client.get("/pm").get_data(as_text=True)
    assert "All schedules" in html
    assert "Quarterly roof check" in html
    assert 'name="inline_count_' in html and 'value="3"' in html  # editable in the row
    assert "2026-12-01" in html
    assert "Never" in html  # no run yet
    assert "Disabled" in html
    assert "Winter (Dec, Jan, Feb)" in html


def test_manager_cannot_see_schedules_for_properties_they_cannot_access(app, db, people):
    other = Property(name="Other building", address="1 Elm St", active=True)
    db.add(other)
    db.commit()
    make_schedule(db, other.id, name="Secret other-building PM")
    client = app.test_client()
    client.post("/act-as", data={"user_id": people["manager"].id})
    html = client.get("/pm").get_data(as_text=True)
    assert "Secret other-building PM" not in html


def test_admin_can_edit_season_and_disable_from_detail_form(app, db, people):
    prop_id = any_property_id(db)
    schedule = make_schedule(db, prop_id, name="Edit me")
    client = app.test_client()
    client.post("/act-as", data={"user_id": people["admin"].id})
    response = client.post(f"/pm/{schedule.id}/update", data={
        "name": "Edit me", "interval_count": "1", "interval_unit": "months",
        "season": "Custom", "months": ["4", "10"], "priority": "Normal",
        "next_due_date": "2026-05-01",
        # "active" omitted: unchecked means disabled
    })
    assert response.status_code == 302
    db.expire_all()
    schedule = db.get(PMSchedule, schedule.id)
    assert schedule.season == "Custom"
    assert schedule.custom_months == "4,10"
    assert schedule.active is False


def test_custom_season_requires_a_month(app, db, people):
    prop_id = any_property_id(db)
    schedule = make_schedule(db, prop_id, name="Needs months", season="Spring")
    client = app.test_client()
    client.post("/act-as", data={"user_id": people["admin"].id})
    client.post(f"/pm/{schedule.id}/update", data={
        "name": "Needs months", "interval_count": "1", "interval_unit": "months",
        "season": "Custom", "priority": "Normal", "active": "on",
    })
    db.expire_all()
    schedule = db.get(PMSchedule, schedule.id)
    assert schedule.season == "Spring"  # unchanged because the form was rejected
