"""Version 1.01: simpler menu, home screen counts, filter chips, step form, owner summary."""
import datetime as dt

from app.models import WorkOrder, WorkOrderCost
from tests.test_multi_property import make_wo_at
from tests.test_routes import login_as
from tests.test_v013 import _unit


def test_side_menu_matches_version_0_22(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/").get_data(as_text=True)
    assert ">Dashboard</a>" in page and ">PM schedules</a>" in page and ">Reports</span>" in page
    assert ">Home</a>" not in page
    login_as(client, people["admin"])
    admin_page = client.get("/").get_data(as_text=True)
    assert ">Admin</span>" in admin_page and ">Lists</a>" in admin_page


def test_bottom_bar_has_the_quick_links(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/").get_data(as_text=True)
    assert 'class="bottombar"' in page and 'class="morebtn"' in page
    assert 'href="/search"' in page


def test_home_shows_three_counts_and_links_to_filtered_lists(app, db, people):
    unit = _unit(db)
    wo = make_wo_at(db, people["admin"], unit)
    wo.due_date = dt.date.today() - dt.timedelta(days=3)
    wo.priority = "Emergency"
    db.commit()
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/").get_data(as_text=True)
    assert "Emergencies" in page and "Past due" in page and "Due this week" in page
    assert "priority=Emergency" in page and "overdue=1" in page
    assert "Needs attention" in page and f"Work at {unit.unit_number}" in page


def test_overdue_chip_filters_the_work_order_list(app, db, people):
    unit = _unit(db)
    late = make_wo_at(db, people["admin"], unit)
    late.due_date = dt.date.today() - dt.timedelta(days=2)
    later = make_wo_at(db, people["admin"], unit)
    later.title = "Not late yet"
    later.due_date = dt.date.today() + dt.timedelta(days=30)
    db.commit()
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/work-orders", query_string={"overdue": "1"}).get_data(as_text=True)
    assert f"Work at {unit.unit_number}" in page and "Not late yet" not in page
    assert 'class="on"' in client.get("/work-orders", query_string={"overdue": "1"}).get_data(as_text=True)


def test_new_work_order_form_is_in_four_steps(app, db, people):
    _unit(db)
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/work-orders/new").get_data(as_text=True)
    for step in ("What is the problem?", "Where is it?", "How urgent is it?", "Who should do it?"):
        assert step in page
    assert 'name="priority" value="Emergency"' in page  # priority is a choice, not a dropdown
    assert "More details (optional)" in page


def test_owner_summary_counts_on_time_and_costs(app, db, people):
    unit = _unit(db)
    done = make_wo_at(db, people["admin"], unit)
    today = dt.date.today()
    done.status = "Completed"
    done.due_date = today
    done.completed_at = dt.datetime.combine(today, dt.time(12, 0))
    db.add(WorkOrderCost(work_order_id=done.id, kind="Vendor", description="Filter", amount=42.5,
                         cost_date=today, property_id=done.property_id))
    db.commit()
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/owner-summary", query_string={"month": today.strftime("%Y-%m")}).get_data(as_text=True)
    assert "Jobs finished" in page and "100%" in page
    assert "$42.50" in page and f"Unit {unit.unit_number}" in page
    assert "Print or save as PDF" in page


def test_owner_summary_is_for_managers_only(app, db, people):
    client = app.test_client()
    login_as(client, people["viewer"])
    assert client.get("/owner-summary").status_code == 403
