"""Checklists: a list view with a detail page, one row per item, a Done checkbox per item on a work
order, adding a checklist to an existing work order or PM schedule, and the PM-to-work-order copy."""
import datetime as dt

from sqlalchemy import select

from app import services
from app.models import ChecklistTemplate, ChecklistTemplateItem, PMSchedule, WorkOrder, WorkOrderChecklistItem
from tests.test_multi_property import make_wo_at, ranstead
from tests.test_routes import login_as
from tests.test_v013 import _unit


def _template(db, name="Weekly walk", items=("Check filter", "Check belt")):
    prop = ranstead(db)
    t = ChecklistTemplate(property_id=prop.id, name=name, items=[
        ChecklistTemplateItem(sort_order=i, description=d) for i, d in enumerate(items, start=1)])
    db.add(t)
    db.commit()
    return t


def test_checklists_menu_opens_a_list_view(app, db, people):
    _template(db)
    client = app.test_client()
    login_as(client, people["manager"])
    assert 'href="/checklists"' in client.get("/").get_data(as_text=True)
    page = client.get("/checklists").get_data(as_text=True)
    assert ">Weekly walk</a>" in page
    assert "Search checklists" in page  # the search box, like Assets


def test_list_search_finds_checklists_by_item_text(app, db, people):
    _template(db, name="Weekly walk", items=("Check filter",))
    _template(db, name="Monthly", items=("Test the boiler",))
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get("/checklists", query_string={"q": "boiler"}).get_data(as_text=True)
    assert ">Monthly</a>" in page and ">Weekly walk</a>" not in page


def test_detail_page_shows_each_item_as_a_row(app, db, people):
    t = _template(db)
    client = app.test_client()
    login_as(client, people["manager"])
    page = client.get(f"/checklists/{t.id}").get_data(as_text=True)
    assert 'value="Check filter"' in page and 'value="Check belt"' in page
    assert f"/checklists/{t.id}/items" in page  # add-an-item form


def test_items_can_be_added_edited_moved_and_removed(app, db, people):
    t = _template(db)
    client = app.test_client()
    login_as(client, people["manager"])
    client.post(f"/checklists/{t.id}/items", data={"description": "Log the reading"})
    db.expire_all()
    assert [i.description for i in db.get(ChecklistTemplate, t.id).items][-1] == "Log the reading"

    first = sorted(db.get(ChecklistTemplate, t.id).items, key=lambda i: i.sort_order)[0]
    client.post(f"/checklists/{t.id}/items/{first.id}", data={"description": "Check the filter size"})
    db.expire_all()
    assert db.get(ChecklistTemplateItem, first.id).description == "Check the filter size"

    belt = db.scalar(select(ChecklistTemplateItem).where(ChecklistTemplateItem.description == "Check belt"))
    client.post(f"/checklists/{t.id}/items/{belt.id}/move", data={"direction": "up"})
    db.expire_all()
    ordered = [i.description for i in sorted(db.get(ChecklistTemplate, t.id).items, key=lambda i: i.sort_order)]
    assert ordered[:2] == ["Check belt", "Check the filter size"]

    client.post(f"/checklists/{t.id}/items/{belt.id}/delete")
    db.expire_all()
    assert "Check belt" not in [i.description for i in db.get(ChecklistTemplate, t.id).items]


def test_item_cannot_be_changed_through_another_checklist(app, db, people):
    t1 = _template(db, name="One")
    t2 = _template(db, name="Two", items=("Other",))
    item = t2.items[0]
    client = app.test_client()
    login_as(client, people["manager"])
    assert client.post(f"/checklists/{t1.id}/items/{item.id}", data={"description": "Hijack"}).status_code == 404


def test_checklist_name_and_in_use_flag_are_saved(app, db, people):
    t = _template(db)
    client = app.test_client()
    login_as(client, people["manager"])
    client.post(f"/checklists/{t.id}", data={"name": "Weekly walk v2", "description": "Lobby first", "active": "on"})
    db.expire_all()
    t = db.get(ChecklistTemplate, t.id)
    assert (t.name, t.description, t.active) == ("Weekly walk v2", "Lobby first", True)
    client.post(f"/checklists/{t.id}", data={"name": "Weekly walk v2"})  # in-use box cleared
    db.expire_all()
    assert db.get(ChecklistTemplate, t.id).active is False


def test_new_checklist_starts_empty_and_opens_its_page(app, db, people):
    client = app.test_client()
    login_as(client, people["manager"])
    response = client.post("/checklists", data={"name": "Fire walk", "property_id": ranstead(db).id})
    assert response.status_code == 302 and "/checklists/" in response.headers["Location"]
    t = db.scalar(select(ChecklistTemplate).where(ChecklistTemplate.name == "Fire walk"))
    assert t is not None and t.items == []


def test_work_order_items_have_a_done_checkbox_that_ticks_and_unticks(app, db, people):
    wo = make_wo_at(db, people["admin"], _unit(db))
    item = WorkOrderChecklistItem(work_order_id=wo.id, sort_order=1, description="Check filter")
    db.add(item)
    db.commit()
    client = app.test_client()
    login_as(client, people["manager"])
    assert 'name="done"' in client.get(f"/work-orders/{wo.id}").get_data(as_text=True)
    client.post(f"/work-orders/{wo.id}/checklist/{item.id}", data={"done": "1"})
    db.expire_all()
    assert db.get(WorkOrderChecklistItem, item.id).result == "Done"
    client.post(f"/work-orders/{wo.id}/checklist/{item.id}", data={})  # box cleared
    db.expire_all()
    assert db.get(WorkOrderChecklistItem, item.id).result is None


def test_work_order_cannot_complete_until_every_item_is_ticked(db, people):
    wo = make_wo_at(db, people["admin"], _unit(db))
    a = WorkOrderChecklistItem(work_order_id=wo.id, sort_order=1, description="One")
    b = WorkOrderChecklistItem(work_order_id=wo.id, sort_order=2, description="Two")
    db.add_all([a, b])
    db.commit()
    services.set_checklist_item_done(db, a, True, people["admin"])
    db.commit()
    try:
        services.complete_work_order(db, wo, "Did it", people["admin"])
    except ValueError as exc:
        assert "Tick every checklist item" in str(exc)
    else:
        raise AssertionError("completion should be refused")
    db.rollback()


def test_checklist_is_added_to_an_existing_work_order(app, db, people):
    t = _template(db)
    wo = make_wo_at(db, people["admin"], _unit(db))
    client = app.test_client()
    login_as(client, people["manager"])
    client.post(f"/work-orders/{wo.id}/checklist-template", data={"template_id": t.id})
    db.expire_all()
    wo = db.get(WorkOrder, wo.id)
    assert [i.description for i in wo.checklist_items] == ["Check filter", "Check belt"]
    client.post(f"/work-orders/{wo.id}/checklist-template", data={"template_id": t.id})  # refused
    db.expire_all()
    assert len(db.get(WorkOrder, wo.id).checklist_items) == 2


def test_work_order_detail_offers_the_add_form(app, db, people):
    _template(db)
    wo = make_wo_at(db, people["admin"], _unit(db))
    client = app.test_client()
    login_as(client, people["manager"])
    assert "Add checklist" in client.get(f"/work-orders/{wo.id}").get_data(as_text=True)


def test_pm_schedule_checklist_can_be_set_after_creation(app, db, people):
    t = _template(db)
    prop = ranstead(db)
    s = PMSchedule(property_id=prop.id, name="Replace filter", next_due_date=dt.date(2026, 11, 1),
                   interval_count=3, interval_unit="months", priority="Normal", active=True)
    db.add(s)
    db.commit()
    client = app.test_client()
    login_as(client, people["manager"])
    client.post(f"/pm/{s.id}/update", data={"name": "Replace filter", "interval_count": "3",
                                            "interval_unit": "months", "priority": "Normal",
                                            "checklist_template_id": t.id, "active": "on"})
    db.expire_all()
    assert db.get(PMSchedule, s.id).checklist_template_id == t.id


def test_pm_checklist_transfers_to_the_work_order_it_creates(app, db, people):
    t = _template(db)
    prop = ranstead(db)
    s = PMSchedule(property_id=prop.id, name="Replace HVAC filter", next_due_date=dt.date(2026, 10, 1),
                   interval_count=1, interval_unit="months", priority="Normal", active=True,
                   unit_id=_unit(db).id, checklist_template_id=t.id)
    db.add(s)
    db.commit()
    created = services.generate_due_pm(db, dt.date(2026, 10, 21), None)
    db.commit()
    wo = next(w for w in created if w.source_pm_schedule_id == s.id)
    assert [i.description for i in wo.checklist_items] == ["Check filter", "Check belt"]


def test_viewer_cannot_manage_checklists(app, db, people):
    t = _template(db)
    client = app.test_client()
    login_as(client, people["viewer"])
    assert client.get("/checklists").status_code == 403
    assert client.get(f"/checklists/{t.id}").status_code == 403
    assert client.post(f"/checklists/{t.id}/items", data={"description": "x"}).status_code == 403
