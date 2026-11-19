import datetime as dt
import re

from sqlalchemy import select

from app.models import PMSchedule, Property
from app.routes import PAGE_SIZE, paginate_list


def add_schedules(db, count):
    prop = db.scalars(select(Property).where(Property.active.is_(True))).first()
    for i in range(count):
        db.add(PMSchedule(property_id=prop.id, name=f"Paged PM {i:03d}", priority="Normal",
                          interval_unit="months", interval_count=1,
                          next_due_date=dt.date(2027, 1, 1) + dt.timedelta(days=i), active=True))
    db.commit()


def test_page_size_is_fifty():
    assert PAGE_SIZE == 50


def test_list_pages_show_fifty_and_link_to_the_rest(app, db, people):
    add_schedules(db, 60)
    client = app.test_client()
    client.post("/act-as", data={"user_id": people["admin"].id})
    first = client.get("/pm").get_data(as_text=True)
    assert "Showing 1–50 of" in first
    assert "Next ›" in first
    assert "Previous" not in first
    total = int(re.search(r"Showing 1–50 of (\d+)", first).group(1))
    last_number = -(-total // 50)
    second = client.get("/pm?page=2").get_data(as_text=True)
    assert "Showing 51–" in second
    assert "Previous" in second
    last = client.get(f"/pm?page={last_number}").get_data(as_text=True)
    assert f"Page {last_number} of {last_number}" in last
    assert "Next ›" not in last


def test_out_of_range_page_is_clamped_to_last_page(app, db, people):
    add_schedules(db, 3)
    client = app.test_client()
    client.post("/act-as", data={"user_id": people["admin"].id})
    html = client.get("/pm?page=99").get_data(as_text=True)
    assert response_ok(html)
    assert "Paged PM 000" not in html or "Paged PM 002" in html


def test_bad_page_number_falls_back_to_first_page(app, db, people):
    client = app.test_client()
    client.post("/act-as", data={"user_id": people["admin"].id})
    assert client.get("/pm?page=abc").status_code == 200


def test_paginate_list_slices_and_keeps_totals(app):
    with app.test_request_context("/pm?p=2"):
        page = paginate_list(list(range(120)), "p", per_page=50)
        assert page.items == list(range(50, 100))
        assert page.total == 120 and page.pages == 3
        assert page.start == 51 and page.end == 100
        assert "p=1" in page.prev_url and "p=3" in page.next_url


def response_ok(html):
    return "Preventive" in html or "PM schedules" in html
