import datetime as dt

import pytest
from sqlalchemy import func, select

from app import services
from app.models import (
    ChangeHistory, OPEN_STATUSES, PMSchedule, Unit, WorkOrder, WorkOrderChecklistItem,
)
from tests.conftest import TODAY


def lookup(db, list_name, value):
    return services.get_lookup(db, list_name, value)


def first_unit(db):
    return db.scalars(select(Unit).order_by(Unit.unit_number)).first()


def make_wo(db, actor, unit, classification="Corrective", assignments=(), **extra):
    data = {
        "property_id": unit.property_id,
        "unit_id": unit.id,
        "classification_id": lookup(db, "classification", classification).id,
        "priority": "Normal",
        "title": "Test work",
        "assignments": list(assignments),
        **extra,
    }
    wo = services.create_work_order(db, data, actor)
    db.commit()
    return wo


# ---- PM generation ----------------------------------------------------------

def test_pm_generation_is_idempotent(db):
    first = services.generate_due_pm(db, today=TODAY)
    db.commit()
    assert len(first) > 0, "seeded schedules should be due on the seed date"
    second = services.generate_due_pm(db, today=TODAY)
    db.commit()
    assert second == [], "a second run on the same day must not create duplicates"


def test_pm_generated_work_orders_are_pm_classified(db):
    created = services.generate_due_pm(db, today=TODAY)
    db.commit()
    pm_id = lookup(db, "classification", "PM").id
    assert all(wo.classification_id == pm_id for wo in created)
    assert all(wo.source_pm_schedule_id for wo in created)


def test_pm_schedule_advances_past_today(db):
    services.generate_due_pm(db, today=TODAY)
    db.commit()
    overdue = db.scalar(select(func.count(PMSchedule.id)).where(PMSchedule.next_due_date <= TODAY))
    assert overdue == 0


def test_missed_periods_catch_up_to_one_work_order(db):
    schedule = db.scalars(select(PMSchedule)).first()
    schedule.next_due_date = TODAY - dt.timedelta(days=400)
    db.commit()
    created = [wo for wo in services.generate_due_pm(db, today=TODAY) if wo.source_pm_schedule_id == schedule.id]
    db.commit()
    assert len(created) == 1
    assert schedule.next_due_date > TODAY


# ---- Visibility -------------------------------------------------------------

def test_technician_sees_only_assigned_work_and_unassigned_read_only(db, people):
    unit = first_unit(db)
    hvac_group = next(w for w in people["hvac"].workgroups)
    assigned_hvac = make_wo(db, people["admin"], unit,
                            assignments=[("user", people["hvac"].id)])
    maint_only = make_wo(db, people["admin"], unit,
                         assignments=[("user", people["maint"].id)])
    unassigned = make_wo(db, people["admin"], unit)

    hvac_visible = {w.id for w in db.scalars(services.visible_work_orders(people["hvac"]))}
    assert assigned_hvac.id in hvac_visible
    assert maint_only.id not in hvac_visible
    assert unassigned.id in hvac_visible
    assert not services.can_edit_work_order(db, people["hvac"], unassigned)
    assert services.can_edit_work_order(db, people["hvac"], assigned_hvac)
    assert hvac_group is not None


def test_workgroup_assignment_is_visible_to_members(db, people):
    unit = first_unit(db)
    group = people["hvac"].workgroups[0]
    wo = make_wo(db, people["admin"], unit, assignments=[("workgroup", group.id)])
    assert services.can_view_work_order(db, people["hvac"], wo)
    assert not services.can_view_work_order(db, people["maint"], wo)


def test_viewer_is_read_only(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit)
    assert services.can_view_work_order(db, people["viewer"], wo)
    assert not services.can_edit_work_order(db, people["viewer"], wo)


def test_manager_sees_all_work_in_assigned_property(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit, assignments=[("user", people["maint"].id)])
    assert services.can_edit_work_order(db, people["manager"], wo)


# ---- Completion and edits ---------------------------------------------------

def test_corrective_completion_requires_failure_coding(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit, classification="Corrective")
    services.set_status(db, wo, "In progress", people["admin"])
    with pytest.raises(ValueError, match="condition, failure, and action"):
        services.complete_work_order(db, wo, "Fixed it", people["admin"])


def test_completion_requires_checklist_results(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit, classification="PM")
    db.add(WorkOrderChecklistItem(work_order_id=wo.id, sort_order=1, description="Lobby clear"))
    db.commit()
    with pytest.raises(ValueError, match="checklist"):
        services.complete_work_order(db, wo, "Walked the building", people["admin"])


def test_completion_requires_notes(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit, classification="PM")
    with pytest.raises(ValueError, match="Describe the work"):
        services.complete_work_order(db, wo, "   ", people["admin"])


def test_completed_work_order_needs_reason_to_edit_and_reason_is_recorded(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit, classification="PM")
    services.complete_work_order(db, wo, "Done", people["admin"])
    db.commit()
    with pytest.raises(ValueError, match="Enter a reason"):
        services.edit_work_order(db, wo, {"title": "Changed"}, people["admin"], None)
    db.rollback()
    services.edit_work_order(db, wo, {"title": "Changed"}, people["admin"], "Typo in title")
    db.commit()
    entry = db.scalars(select(ChangeHistory).where(
        ChangeHistory.record_id == wo.id, ChangeHistory.action == "update")).all()[-1]
    assert entry.reason == "Typo in title"
    assert "title" in entry.changed_fields


def test_status_dropdown_cannot_skip_completion_rules(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit, classification="Corrective")
    with pytest.raises(ValueError, match="Mark completed"):
        services.set_status(db, wo, "Completed", people["admin"])


def test_change_history_records_create(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit)
    creates = db.scalars(select(ChangeHistory).where(
        ChangeHistory.record_id == wo.id, ChangeHistory.action == "create")).all()
    assert len(creates) == 1


# ---- Occupancy --------------------------------------------------------------

def test_occupancy_is_copied_at_creation_and_not_changed_later(db, people):
    unit = first_unit(db)
    unit.occupancy_status = "Leased"
    db.commit()
    wo = make_wo(db, people["admin"], unit)
    assert wo.occupancy_at_creation == "Leased"
    services.change_occupancy(db, unit, "Vacant", people["admin"])
    db.commit()
    db.refresh(wo)
    assert wo.occupancy_at_creation == "Leased"


def test_tenant_notes_dropped_for_vacant_units(db, people):
    unit = first_unit(db)
    unit.occupancy_status = "Vacant"
    db.commit()
    wo = make_wo(db, people["admin"], unit, tenant_entry_notes="Pet inside")
    assert wo.tenant_entry_notes is None


# ---- Dashboard --------------------------------------------------------------

def test_dashboard_lists_overdue_for_technician(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit, assignments=[("user", people["hvac"].id)],
                 due_date=TODAY - dt.timedelta(days=3))
    data = services.technician_dashboard(db, people["hvac"], None, today=TODAY)
    assert wo.id in {w.id for w in data["overdue"]}
    assert wo.status in OPEN_STATUSES


# ---- Deactivate, never delete -----------------------------------------------

def test_work_orders_are_never_deleted_by_status_change(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit)
    services.set_status(db, wo, "Cancelled", people["admin"])
    db.commit()
    assert db.get(WorkOrder, wo.id) is not None


# ---- Location hierarchy -----------------------------------------------------

def test_scope_derives_broader_levels_from_most_specific(db, people):
    from app.models import Floor, Location
    unit = first_unit(db)
    room = db.scalars(select(Location).where(Location.unit_id == unit.id)).first()
    if room is None:
        room = Location(property_id=unit.property_id, floor_id=unit.floor_id, unit_id=unit.id, name="Den")
        db.add(room)
        db.flush()
    scope = services.resolve_scope(db, location_id=room.id)
    assert scope["unit_id"] == unit.id
    assert scope["floor_id"] == unit.floor_id
    assert scope["building_id"] == unit.building_id
    assert scope["property_id"] == unit.property_id


def test_scope_from_building_leaves_floor_and_unit_empty(db, people):
    from app.models import Building
    building = db.scalars(select(Building)).first()
    scope = services.resolve_scope(db, building_id=building.id)
    assert scope == {"property_id": building.property_id, "building_id": building.id,
                     "floor_id": None, "unit_id": None, "location_id": None}


def test_scope_requires_a_level(db, people):
    with pytest.raises(ValueError, match="Choose where"):
        services.resolve_scope(db)


def test_unit_work_order_rolls_up_to_floor_and_building(db, people):
    unit = first_unit(db)
    wo = make_wo(db, people["admin"], unit)
    assert wo.floor_id == unit.floor_id
    assert wo.building_id == unit.building_id
