"""Maj Management CMMS data model (v1 proof of concept).

Location hierarchy:  Property → Building → Floor → Unit → Room (Location)
Equipment, work orders, and PM schedules attach at any level. The more specific
fields are filled in automatically from the chosen level, and the broader ones
(building, floor) are derived, so "everything on Floor 3" is a single filter.
Property is the security boundary for future releases (access by property).

IDs are UUID strings so records can move to Azure PostgreSQL later without
renumbering.
"""
import datetime as dt
import json
import uuid

from sqlalchemy import (
    Boolean, Column, Date, DateTime, ForeignKey, Integer, Numeric, String, Table, Text,
    Index, UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


# Fixed values for v1. Lookups are editable; these are not.
PRIORITIES = ["Emergency", "High", "Normal", "Low"]
WORK_ORDER_STATUSES = ["Open", "Scheduled", "In progress", "On hold", "Completed", "Cancelled"]
OPEN_STATUSES = ["Open", "Scheduled", "In progress", "On hold"]
ROLES = ["Administrator", "Manager", "Technician", "Viewer"]
OCCUPANCY_STATUSES = ["Leased", "Vacant", "Notice given", "Make-ready", "Offline"]
ASSIGNEE_TYPES = ["user", "workgroup", "trade", "vendor"]
INTERVAL_UNITS = ["days", "weeks", "months"]
CHECKLIST_RESULTS = ["Pass", "Fail", "Not applicable"]
VENDOR_STATUSES = ["Active", "Inactive", "Do not use"]
SCOPE_LEVELS = ["property", "floor", "unit", "location"]


class Base(DeclarativeBase):
    pass


# ---- Association tables -------------------------------------------------

user_workgroups = Table(
    "user_workgroups", Base.metadata,
    Column("user_id", String(36), ForeignKey("users.id"), primary_key=True),
    Column("workgroup_id", String(36), ForeignKey("workgroups.id"), primary_key=True),
)

user_properties = Table(
    "user_properties", Base.metadata,
    Column("user_id", String(36), ForeignKey("users.id"), primary_key=True),
    Column("property_id", String(36), ForeignKey("properties.id"), primary_key=True),
    Column("role", String(30)),  # role at this property; empty means the user's own role
)

vendor_properties = Table(
    "vendor_properties", Base.metadata,
    Column("vendor_id", String(36), ForeignKey("vendors.id"), primary_key=True),
    Column("property_id", String(36), ForeignKey("properties.id"), primary_key=True),
)

vendor_trades = Table(
    "vendor_trades", Base.metadata,
    Column("vendor_id", String(36), ForeignKey("vendors.id"), primary_key=True),
    Column("trade_id", String(36), ForeignKey("lookup_values.id"), primary_key=True),
)

# Optional links that drive failure-code suggestions in the UI.
condition_modes = Table(
    "condition_modes", Base.metadata,
    Column("condition_id", String(36), ForeignKey("lookup_values.id"), primary_key=True),
    Column("mode_id", String(36), ForeignKey("lookup_values.id"), primary_key=True),
)

mode_actions = Table(
    "mode_actions", Base.metadata,
    Column("mode_id", String(36), ForeignKey("lookup_values.id"), primary_key=True),
    Column("action_id", String(36), ForeignKey("lookup_values.id"), primary_key=True),
)


# ---- Users ----------------------------------------------------------------

class User(Base):
    __tablename__ = "users"
    __table_args__ = (Index("ux_users_login_name", "login_name", unique=True),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    display_name: Mapped[str] = mapped_column(String(120))
    login_name: Mapped[str | None] = mapped_column(String(120))     # sign-in name, unique when set
    password_hash: Mapped[str | None] = mapped_column(String(255))  # None means the person cannot sign in yet
    email: Mapped[str | None] = mapped_column(String(200))
    mobile_phone: Mapped[str | None] = mapped_column(String(40))
    role: Mapped[str] = mapped_column(String(30), default="Technician")
    notification_email: Mapped[bool] = mapped_column(Boolean, default=True)
    notification_sms: Mapped[bool] = mapped_column(Boolean, default=False)
    # Filled in when Entra ID sign-in is added (phase two).
    entra_object_id: Mapped[str | None] = mapped_column(String(64))
    # Hourly cost of this person's work. Each time entry keeps the rate in force when it was logged.
    hourly_rate: Mapped[float | None] = mapped_column(Numeric(10, 2, asdecimal=False))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)

    workgroups: Mapped[list["Workgroup"]] = relationship(secondary=user_workgroups)
    properties: Mapped[list["Property"]] = relationship(secondary=user_properties)


class Workgroup(Base):
    __tablename__ = "workgroups"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120))
    property_id: Mapped[str | None] = mapped_column(ForeignKey("properties.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


# ---- Location hierarchy ---------------------------------------------------

class Property(Base):
    __tablename__ = "properties"
    __table_args__ = (Index("ux_properties_code", "code", unique=True),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code: Mapped[str | None] = mapped_column(String(8))  # short code used in record numbers, e.g. RANS
    name: Mapped[str] = mapped_column(String(200))
    address: Mapped[str] = mapped_column(String(300))  # required: every property has an address
    portfolio_id: Mapped[str | None] = mapped_column(ForeignKey("portfolios.id"), index=True)
    appfolio_id: Mapped[str | None] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Portfolio(Base):
    """A business unit: a group of properties for reporting and access."""
    __tablename__ = "portfolios"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class NumberSequence(Base):
    """Next record number for one property and one kind (WO or RQ)."""
    __tablename__ = "number_sequences"
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)


class Building(Base):
    __tablename__ = "buildings"
    __table_args__ = (UniqueConstraint("property_id", "name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    year_built: Mapped[int | None] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Floor(Base):
    __tablename__ = "floors"
    __table_args__ = (UniqueConstraint("building_id", "name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    building_id: Mapped[str] = mapped_column(ForeignKey("buildings.id"), index=True)
    name: Mapped[str] = mapped_column(String(60))  # e.g., "Floor 3"
    level: Mapped[int | None] = mapped_column(Integer)  # sort order
    active: Mapped[bool] = mapped_column(Boolean, default=True)


def unit_sort_key(unit_number: str | None) -> int:
    """Numeric order for unit numbers: 209 comes before 1001. Numbers without digits sort last."""
    digits = "".join(ch for ch in (unit_number or "") if ch.isdigit())
    return int(digits) if digits else 10**9


class Unit(Base):
    __tablename__ = "units"
    __table_args__ = (UniqueConstraint("property_id", "unit_number"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), index=True)
    floor_id: Mapped[str | None] = mapped_column(ForeignKey("floors.id"), index=True)
    unit_number: Mapped[str] = mapped_column(String(20))
    sort_key: Mapped[int | None] = mapped_column(Integer, index=True)  # set from unit_number by unit_sort_key
    occupancy_status: Mapped[str] = mapped_column(String(30), default="Vacant")
    occupancy_updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    # Reserved for the AppFolio integration.
    appfolio_id: Mapped[str | None] = mapped_column(String(64))
    last_synced_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    building: Mapped["Building | None"] = relationship(foreign_keys=[building_id])
    building: Mapped["Building | None"] = relationship(foreign_keys=[building_id])
    floor: Mapped["Floor | None"] = relationship(foreign_keys=[floor_id])


class Location(Base):
    """A room or area. Sits on a floor (common area) or inside a unit."""
    __tablename__ = "locations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    floor_id: Mapped[str | None] = mapped_column(ForeignKey("floors.id"), index=True)
    unit_id: Mapped[str | None] = mapped_column(ForeignKey("units.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    location_type: Mapped[str] = mapped_column(String(60), default="Room")
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    floor: Mapped["Floor | None"] = relationship(foreign_keys=[floor_id])
    unit: Mapped["Unit | None"] = relationship(foreign_keys=[unit_id])


class Asset(Base):
    __tablename__ = "assets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), index=True)
    floor_id: Mapped[str | None] = mapped_column(ForeignKey("floors.id"), index=True)
    unit_id: Mapped[str | None] = mapped_column(ForeignKey("units.id"), index=True)
    location_id: Mapped[str | None] = mapped_column(ForeignKey("locations.id"), index=True)
    parent_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id"))
    asset_type_id: Mapped[str] = mapped_column(ForeignKey("lookup_values.id"))
    name: Mapped[str] = mapped_column(String(160))
    make: Mapped[str | None] = mapped_column(String(120))
    model: Mapped[str | None] = mapped_column(String(120))
    serial_number: Mapped[str | None] = mapped_column(String(120))
    install_date: Mapped[dt.date | None] = mapped_column(Date)
    warranty_expires: Mapped[dt.date | None] = mapped_column(Date)
    expected_life_years: Mapped[int | None] = mapped_column(Integer)
    # Regulated equipment (fire pumps, fire suppression, elevators, generators).
    certificate_expires: Mapped[dt.date | None] = mapped_column(Date)
    inspection_due: Mapped[dt.date | None] = mapped_column(Date)
    appfolio_id: Mapped[str | None] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    asset_type: Mapped["LookupValue"] = relationship(foreign_keys=[asset_type_id])
    building: Mapped["Building | None"] = relationship(foreign_keys=[building_id])
    floor: Mapped["Floor | None"] = relationship(foreign_keys=[floor_id])
    unit: Mapped["Unit | None"] = relationship(foreign_keys=[unit_id])
    location: Mapped["Location | None"] = relationship(foreign_keys=[location_id])


# ---- Editable lookups -----------------------------------------------------

class LookupValue(Base):
    """One table for all editable lists: classification, trade, asset type,
    failure condition / failure mode / failure action, request source,
    location type, and document category."""
    __tablename__ = "lookup_values"
    __table_args__ = (UniqueConstraint("list_name", "value"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    list_name: Mapped[str] = mapped_column(String(40), index=True)
    value: Mapped[str] = mapped_column(String(120))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


# ---- Vendors ----------------------------------------------------------------

class Vendor(Base):
    __tablename__ = "vendors"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    company_name: Mapped[str] = mapped_column(String(200))
    contact_name: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(40))
    email: Mapped[str | None] = mapped_column(String(200))
    license_number: Mapped[str | None] = mapped_column(String(80))
    license_expires: Mapped[dt.date | None] = mapped_column(Date)
    insurance_expires: Mapped[dt.date | None] = mapped_column(Date)
    w9_on_file: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(30), default="Active")
    appfolio_id: Mapped[str | None] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    trades: Mapped[list[LookupValue]] = relationship(secondary=vendor_trades)
    properties: Mapped[list["Property"]] = relationship(secondary=vendor_properties)


# ---- Preventive maintenance and checklists ----------------------------------

class ChecklistTemplate(Base):
    __tablename__ = "checklist_templates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    items: Mapped[list["ChecklistTemplateItem"]] = relationship(
        order_by="ChecklistTemplateItem.sort_order", cascade="all, delete-orphan")


class ChecklistTemplateItem(Base):
    __tablename__ = "checklist_template_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    template_id: Mapped[str] = mapped_column(ForeignKey("checklist_templates.id"), index=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str] = mapped_column(String(300))


SEASON_CHOICES = ["Year-round", "Spring", "Summer", "Fall", "Winter", "Custom"]
SEASON_MONTHS = {"Spring": (3, 4, 5), "Summer": (6, 7, 8), "Fall": (9, 10, 11), "Winter": (12, 1, 2)}
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def run_months_for(season: str | None, custom_months: str | None) -> frozenset[int] | None:
    """Months (1-12) a schedule may run in. None means every month."""
    season = season or "Year-round"
    if season == "Year-round":
        return None
    if season == "Custom":
        months = {int(m) for m in (custom_months or "").split(",") if m.strip().isdigit()
                  and 1 <= int(m) <= 12}
        return frozenset(months) if months else None
    return frozenset(SEASON_MONTHS[season])


# Several assets can be attached to one PM schedule or work order. The single asset_id column
# on each record holds the first of them (by name) so older screens and reports keep working.
pm_schedule_assets = Table(
    "pm_schedule_assets", Base.metadata,
    Column("schedule_id", ForeignKey("pm_schedules.id", ondelete="CASCADE"), primary_key=True),
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
)
work_order_assets = Table(
    "work_order_assets", Base.metadata,
    Column("work_order_id", ForeignKey("work_orders.id", ondelete="CASCADE"), primary_key=True),
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
)


class PMSchedule(Base):
    __tablename__ = "pm_schedules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(Text)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"))
    floor_id: Mapped[str | None] = mapped_column(ForeignKey("floors.id"))
    unit_id: Mapped[str | None] = mapped_column(ForeignKey("units.id"))
    location_id: Mapped[str | None] = mapped_column(ForeignKey("locations.id"))
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id"))
    priority: Mapped[str] = mapped_column(String(20), default="Normal")
    interval_unit: Mapped[str] = mapped_column(String(20), default="months")
    interval_count: Mapped[int] = mapped_column(Integer, default=3)
    next_due_date: Mapped[dt.date] = mapped_column(Date)
    last_generated_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    default_trade_id: Mapped[str | None] = mapped_column(ForeignKey("lookup_values.id"))
    default_workgroup_id: Mapped[str | None] = mapped_column(ForeignKey("workgroups.id"))
    checklist_template_id: Mapped[str | None] = mapped_column(ForeignKey("checklist_templates.id"))
    # Seasonal running: a SEASON_CHOICES value. "Custom" uses custom_months ("3,4,5").
    season: Mapped[str | None] = mapped_column(String(20))
    custom_months: Mapped[str | None] = mapped_column(String(40))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    building: Mapped["Building | None"] = relationship(foreign_keys=[building_id])
    floor: Mapped["Floor | None"] = relationship(foreign_keys=[floor_id])
    unit: Mapped["Unit | None"] = relationship(foreign_keys=[unit_id])
    location: Mapped["Location | None"] = relationship(foreign_keys=[location_id])
    asset: Mapped["Asset | None"] = relationship(foreign_keys=[asset_id])
    assets: Mapped[list["Asset"]] = relationship(secondary=pm_schedule_assets, order_by="Asset.name")

    def run_months(self) -> frozenset[int] | None:
        return run_months_for(self.season, self.custom_months)

    def season_text(self) -> str:
        season = self.season or "Year-round"
        if season == "Custom":
            months = sorted(self.run_months() or [])
            return "Only " + ", ".join(MONTH_NAMES[m - 1] for m in months) if months else "Year-round"
        if season == "Year-round":
            return "Year-round"
        return f"{season} ({', '.join(MONTH_NAMES[m - 1] for m in SEASON_MONTHS[season])})"


# ---- Work orders ------------------------------------------------------------

class WorkOrder(Base):
    __tablename__ = "work_orders"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    building_id: Mapped[str | None] = mapped_column(ForeignKey("buildings.id"), index=True)
    floor_id: Mapped[str | None] = mapped_column(ForeignKey("floors.id"), index=True)
    unit_id: Mapped[str | None] = mapped_column(ForeignKey("units.id"), index=True)
    location_id: Mapped[str | None] = mapped_column(ForeignKey("locations.id"), index=True)
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id"), index=True)

    classification_id: Mapped[str] = mapped_column(ForeignKey("lookup_values.id"))
    priority: Mapped[str] = mapped_column(String(20), default="Normal")
    status: Mapped[str] = mapped_column(String(30), default="Open")
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)

    requested_by: Mapped[str | None] = mapped_column(String(120))
    request_source_id: Mapped[str | None] = mapped_column(ForeignKey("lookup_values.id"))
    # Three-part failure coding: condition observed, failure found, action taken.
    condition_id: Mapped[str | None] = mapped_column(ForeignKey("lookup_values.id"))
    failure_mode_id: Mapped[str | None] = mapped_column(ForeignKey("lookup_values.id"))
    action_id: Mapped[str | None] = mapped_column(ForeignKey("lookup_values.id"))

    # Occupancy copied from the unit when the work order is created; never updated after.
    occupancy_at_creation: Mapped[str | None] = mapped_column(String(30))

    due_date: Mapped[dt.date | None] = mapped_column(Date, index=True)
    scheduled_for: Mapped[dt.datetime | None] = mapped_column(DateTime)
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    completed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    completion_notes: Mapped[str | None] = mapped_column(Text)
    signed_off_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    signed_off_at: Mapped[dt.datetime | None] = mapped_column(DateTime)

    tenant_notified: Mapped[bool] = mapped_column(Boolean, default=False)
    tenant_entry_notes: Mapped[str | None] = mapped_column(Text)
    safety_flags: Mapped[str | None] = mapped_column(String(300))
    permit_required: Mapped[bool] = mapped_column(Boolean, default=False)
    permit_number: Mapped[str | None] = mapped_column(String(80))

    source_pm_schedule_id: Mapped[str | None] = mapped_column(ForeignKey("pm_schedules.id"))
    created_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    updated_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    prop: Mapped["Property"] = relationship(foreign_keys=[property_id])
    building: Mapped["Building | None"] = relationship(foreign_keys=[building_id])
    floor: Mapped["Floor | None"] = relationship(foreign_keys=[floor_id])
    unit: Mapped["Unit | None"] = relationship(foreign_keys=[unit_id])
    location: Mapped["Location | None"] = relationship(foreign_keys=[location_id])
    asset: Mapped["Asset | None"] = relationship(foreign_keys=[asset_id])
    assets: Mapped[list["Asset"]] = relationship(secondary=work_order_assets, order_by="Asset.name")
    classification: Mapped[LookupValue] = relationship(foreign_keys=[classification_id])
    condition: Mapped["LookupValue | None"] = relationship(foreign_keys=[condition_id])
    failure_mode: Mapped["LookupValue | None"] = relationship(foreign_keys=[failure_mode_id])
    action: Mapped["LookupValue | None"] = relationship(foreign_keys=[action_id])
    request_source: Mapped["LookupValue | None"] = relationship(foreign_keys=[request_source_id])
    assignments: Mapped[list["WorkOrderAssignment"]] = relationship(
        cascade="all, delete-orphan", order_by="WorkOrderAssignment.assigned_at")
    time_entries: Mapped[list["TimeEntry"]] = relationship(
        cascade="all, delete-orphan", order_by="TimeEntry.work_date")
    checklist_items: Mapped[list["WorkOrderChecklistItem"]] = relationship(
        cascade="all, delete-orphan", order_by="WorkOrderChecklistItem.sort_order")


class WorkOrderAssignment(Base):
    __tablename__ = "work_order_assignments"
    property_id: Mapped[str | None] = mapped_column(ForeignKey("properties.id"), index=True)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    work_order_id: Mapped[str] = mapped_column(ForeignKey("work_orders.id"), index=True)
    assignee_type: Mapped[str] = mapped_column(String(20))
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    workgroup_id: Mapped[str | None] = mapped_column(ForeignKey("workgroups.id"))
    trade_id: Mapped[str | None] = mapped_column(ForeignKey("lookup_values.id"))
    vendor_id: Mapped[str | None] = mapped_column(ForeignKey("vendors.id"))
    assigned_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    assigned_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    unassigned_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class TimeEntry(Base):
    __tablename__ = "time_entries"
    property_id: Mapped[str | None] = mapped_column(ForeignKey("properties.id"), index=True)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    work_order_id: Mapped[str] = mapped_column(ForeignKey("work_orders.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    work_date: Mapped[dt.date] = mapped_column(Date)
    minutes: Mapped[int] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text)
    # Set only for Start/End timer entries. A timer is running while ended_at is empty.
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    # Costing: the rate snapshot and the cost of this entry at that rate.
    hourly_rate: Mapped[float | None] = mapped_column(Numeric(10, 2, asdecimal=False))
    labor_cost: Mapped[float | None] = mapped_column(Numeric(12, 2, asdecimal=False))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)

    user: Mapped["User"] = relationship(foreign_keys=[user_id])

    @property
    def running(self) -> bool:
        return self.started_at is not None and self.ended_at is None

    @property
    def hours(self) -> float:
        return round(self.minutes / 60, 2)


COST_KINDS = ["Vendor", "Misc"]


class WorkOrderCost(Base):
    """A cost on a work order that is not labor: a vendor's invoice or a miscellaneous cost
    (parts, supplies, rentals). Labor comes from time entries."""
    __tablename__ = "work_order_costs"
    property_id: Mapped[str | None] = mapped_column(ForeignKey("properties.id"), index=True)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    work_order_id: Mapped[str] = mapped_column(ForeignKey("work_orders.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    vendor_id: Mapped[str | None] = mapped_column(ForeignKey("vendors.id"), index=True)
    description: Mapped[str] = mapped_column(String(300))
    amount: Mapped[float] = mapped_column(Numeric(12, 2, asdecimal=False))
    cost_date: Mapped[dt.date] = mapped_column(Date)
    invoice_number: Mapped[str | None] = mapped_column(String(80))
    notes: Mapped[str | None] = mapped_column(Text)
    charge_to: Mapped[str | None] = mapped_column(String(200))      # tenant or lease, when chargeable
    charge_status: Mapped[str | None] = mapped_column(String(20))   # None means not chargeable
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)

    vendor: Mapped["Vendor | None"] = relationship(foreign_keys=[vendor_id])
    work_order: Mapped["WorkOrder"] = relationship(foreign_keys=[work_order_id])


CHARGE_STATUSES = ("Not billed", "Billed", "Paid", "Disputed")


class WorkOrderPart(Base):
    """A part used on a work order: name, quantity and unit cost. If it came from inventory,
    stock_id points to the place it was taken from, so the stock count stays right."""
    __tablename__ = "work_order_parts"
    property_id: Mapped[str | None] = mapped_column(ForeignKey("properties.id"), index=True)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    work_order_id: Mapped[str] = mapped_column(ForeignKey("work_orders.id"), index=True)
    part_name: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[float] = mapped_column(Numeric(12, 2, asdecimal=False))
    stock_id: Mapped[str | None] = mapped_column(ForeignKey("inventory_stock.id"), index=True)
    unit_cost: Mapped[float] = mapped_column(Numeric(12, 2, asdecimal=False))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)

    @property
    def total(self) -> float:
        return round((self.quantity or 0) * (self.unit_cost or 0), 2)


class WorkOrderChecklistItem(Base):
    __tablename__ = "work_order_checklist_items"
    property_id: Mapped[str | None] = mapped_column(ForeignKey("properties.id"), index=True)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    work_order_id: Mapped[str] = mapped_column(ForeignKey("work_orders.id"), index=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str] = mapped_column(String(300))
    result: Mapped[str | None] = mapped_column(String(20))
    notes: Mapped[str | None] = mapped_column(Text)
    recorded_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class Document(Base):
    """Photos and documents. Files live on disk in v1; the storage name is the
    reference Azure Blob Storage will replace later."""
    __tablename__ = "documents"
    property_id: Mapped[str | None] = mapped_column(ForeignKey("properties.id"), index=True)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    parent_type: Mapped[str] = mapped_column(String(30), index=True)  # work_order, asset, vendor, unit, floor, location
    parent_id: Mapped[str] = mapped_column(String(36), index=True)
    file_name: Mapped[str] = mapped_column(String(260))
    stored_name: Mapped[str] = mapped_column(String(80), unique=True)
    content_type: Mapped[str | None] = mapped_column(String(120))
    category_id: Mapped[str | None] = mapped_column(ForeignKey("lookup_values.id"))
    expires_on: Mapped[dt.date | None] = mapped_column(Date)
    uploaded_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    uploaded_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


# ---- Audit history ----------------------------------------------------------

class ChangeHistory(Base):
    __tablename__ = "change_history"
    property_id: Mapped[str | None] = mapped_column(ForeignKey("properties.id"), index=True)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    table_name: Mapped[str] = mapped_column(String(60), index=True)
    record_id: Mapped[str] = mapped_column(String(36), index=True)
    action: Mapped[str] = mapped_column(String(20))  # create or update
    changed_fields: Mapped[str] = mapped_column(Text)  # JSON: field -> [old, new]
    reason: Mapped[str | None] = mapped_column(Text)
    changed_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    changed_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    # The record's name when the change was made, so the audit log reads well after deletion.
    record_label: Mapped[str | None] = mapped_column(String(200))


class ArchivedRecord(Base):
    """A deleted record, kept for reference and investigation. It is removed from every
    day-to-day screen. Its field-level history stays in the audit log (change_history)."""
    __tablename__ = "archived_records"
    property_id: Mapped[str | None] = mapped_column(ForeignKey("properties.id"), index=True)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    table_name: Mapped[str] = mapped_column(String(60), index=True)
    record_id: Mapped[str] = mapped_column(String(36), index=True)
    label: Mapped[str] = mapped_column(String(200))
    snapshot: Mapped[str] = mapped_column(Text)  # JSON: {"fields": {...}, "documents": [{...}]}
    archived_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    archived_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


def history_payload(fields: dict) -> str:
    return json.dumps(fields, default=str, sort_keys=True)


# ---- Service requests (no-login portal) ------------------------------------
# Separate from work orders. A request becomes a work order only when a staff
# member accepts it; a rejected request keeps its reason.

REQUEST_STATUSES = ("New", "Accepted", "Rejected")


class ServiceRequest(Base):
    __tablename__ = "requests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    number: Mapped[str] = mapped_column(String(20), unique=True)
    property_id: Mapped[str] = mapped_column(String(36), ForeignKey("properties.id"))
    building_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("buildings.id"))
    floor_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("floors.id"))
    unit_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("units.id"))
    location_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("locations.id"))
    area: Mapped[str | None] = mapped_column(String(200))
    requester_name: Mapped[str] = mapped_column(String(200))
    requester_email: Mapped[str] = mapped_column(String(200))
    requester_phone: Mapped[str | None] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    urgency: Mapped[str] = mapped_column(String(20), default="Normal")
    permission_to_enter: Mapped[str | None] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="New")
    reject_reason: Mapped[str | None] = mapped_column(Text)
    work_order_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("work_orders.id"))
    decided_by_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id"))
    decided_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    notification_status: Mapped[str | None] = mapped_column(String(80))
    needs_review: Mapped[bool | None] = mapped_column(Boolean, default=False)
    review_reason: Mapped[str | None] = mapped_column(String(200))
    alert_status: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)

    property = relationship("Property")
    building = relationship("Building")
    floor = relationship("Floor")
    unit = relationship("Unit")
    location = relationship("Location")
    work_order = relationship("WorkOrder")


# ---- Barcodes, QR codes and spare parts -----------------------------------

class Code(Base):
    """A barcode or QR code linked to one record. A record can have many codes,
    but each code value belongs to exactly one record."""
    __tablename__ = "codes"
    __table_args__ = (Index("ux_codes_value", "value", unique=True),
                      Index("ix_codes_entity", "entity_type", "entity_id"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    value: Mapped[str] = mapped_column(String(200))
    code_format: Mapped[str | None] = mapped_column(String(30))   # what the scanner reported, such as qr_code
    entity_type: Mapped[str] = mapped_column(String(30))          # asset, location, unit, inventory, work_order
    entity_id: Mapped[str] = mapped_column(String(36))
    property_id: Mapped[str | None] = mapped_column(ForeignKey("properties.id"), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class InventoryItem(Base):
    """A spare part. Its stock sits in any number of locations (InventoryStock)."""
    __tablename__ = "inventory_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    item_number: Mapped[str | None] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    minimum_quantity: Mapped[float] = mapped_column(Numeric(12, 2, asdecimal=False), default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class InventoryStock(Base):
    """One place a part is kept: a room or area, a row and a bin, with its own quantity and price."""
    __tablename__ = "inventory_stock"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    property_id: Mapped[str] = mapped_column(ForeignKey("properties.id"), index=True)
    item_id: Mapped[str] = mapped_column(ForeignKey("inventory_items.id"), index=True)
    location_id: Mapped[str | None] = mapped_column(ForeignKey("locations.id"), index=True)
    row: Mapped[str | None] = mapped_column(String(40))
    bin: Mapped[str | None] = mapped_column(String(40))
    quantity: Mapped[float] = mapped_column(Numeric(12, 2, asdecimal=False), default=0)
    unit_price: Mapped[float | None] = mapped_column(Numeric(12, 2, asdecimal=False))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)

    location: Mapped["Location | None"] = relationship(foreign_keys=[location_id])
    item: Mapped["InventoryItem"] = relationship(foreign_keys=[item_id])


class ListView(Base):
    """One signed-in person's choice of visible columns for one list screen. Stored on the server,
    so it follows the person between browsers. Missing row = the list's default columns."""
    __tablename__ = "list_views"
    __table_args__ = (UniqueConstraint("user_id", "list_key"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    list_key: Mapped[str] = mapped_column(String(40))
    columns: Mapped[str] = mapped_column(Text)  # JSON list of shown column keys


# ---- Report builder (Release A) ------------------------------------------------------------------

class SavedReport(Base):
    """A report definition: its source, columns, groups, totals, filters and questions, as JSON.
    Anyone signed in can run and copy a report. Only its owner can change or delete it."""
    __tablename__ = "saved_reports"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120))
    definition: Mapped[str] = mapped_column(Text)  # JSON, checked by app/reports/engine.py before saving
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    owner: Mapped["User"] = relationship(foreign_keys=[owner_id])


class ReportFormula(Base):
    """A named formula shared by every report (for example "On time"). Managers and administrators
    change it in one place; each report that uses it picks up the change the next time it runs."""
    __tablename__ = "report_formulas"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    expression: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(String(300))
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    updated_by_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))


class ReportAnswer(Base):
    """One person's last answers to a report's questions, so they are filled in next time."""
    __tablename__ = "report_answers"
    __table_args__ = (UniqueConstraint("user_id", "report_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    report_id: Mapped[str] = mapped_column(ForeignKey("saved_reports.id"), index=True)
    answers: Mapped[str] = mapped_column(Text)  # JSON
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
