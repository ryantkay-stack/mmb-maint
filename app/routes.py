"""Web routes for Maj Management CMMS.

Every route that reads or changes a record checks visibility first, using the
rules in services.py. Forms post back to the same app; there is no separate API
in v1.

Location hierarchy: Property → Building → Floor → Unit → Room.
"""
import datetime as dt
import hmac
import io
import json
import mimetypes
import os
import threading
import time
import uuid

from flask import (
    Blueprint, abort, current_app, flash, g, redirect, render_template, request,
    send_from_directory, session, url_for, Response, jsonify,
)
from openpyxl import Workbook
from openpyxl.styles import Font
from sqlalchemy import case, func as sa_func, or_, select, update
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename

from . import costs, layout, listing, metrics, notify, services
from .models import Code, InventoryItem, InventoryStock  # barcodes, codes and spare parts
from .models import ListView  # per-person list columns
from .models import (
    CHARGE_STATUSES, COST_KINDS, Portfolio, user_properties, vendor_properties, REQUEST_STATUSES, ServiceRequest, WorkOrderCost, WorkOrderPart,
)
from .models import (
    ArchivedRecord, Asset, Building, ChangeHistory, ChecklistTemplate, ChecklistTemplateItem,
    CHECKLIST_RESULTS, Document, Floor, INTERVAL_UNITS, Location, LookupValue,
    OCCUPANCY_STATUSES, OPEN_STATUSES, PMSchedule, PRIORITIES, Property, ROLES, SEASON_CHOICES,
    TimeEntry, Unit, User, Vendor, VENDOR_STATUSES, WORK_ORDER_STATUSES, WorkOrder,
    WorkOrderAssignment, WorkOrderChecklistItem, Workgroup, utcnow,
)

bp = Blueprint("main", __name__)

LOOKUP_LISTS = {
    "classification": "Work order classification",
    "trade": "Trades",
    "asset_type": "Asset types",
    "failure_condition": "Failure conditions (observed)",
    "failure_mode": "Failure modes (found)",
    "failure_action": "Actions (done)",
    "request_source": "Request sources",
    "location_type": "Room types",
    "document_category": "Document categories",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def db():
    return g.db


def me() -> User:
    return g.user


def parse_date(value):
    value = (value or "").strip()
    return dt.date.fromisoformat(value) if value else None


def field(form, name):
    value = (form.get(name) or "").strip()
    return value or None


def require_manager():
    if me() is None or me().role not in ("Administrator", "Manager"):
        abort(403)


def can_see_costs() -> bool:
    """Costs are for administrators and managers. Hourly rates are for administrators only."""
    return me() is not None and me().role in ("Administrator", "Manager")


def _rate_from_form(text: str | None) -> float | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        rate = round(float(text), 2)
    except ValueError:
        raise ValueError("The hourly rate must be a number, such as 32.50.")
    if rate < 0 or rate > 10000:
        raise ValueError("The hourly rate must be between 0 and 10,000.")
    return rate


def require_admin():
    if me() is None or me().role != "Administrator":
        abort(403)


def require_writer():
    if me() is None or me().role == "Viewer":
        abort(403)


def visible_properties():
    q = select(Property).where(Property.active.is_(True)).order_by(Property.name)
    prop_ids = services.visible_property_ids(me())
    if prop_ids is not None:
        q = q.where(Property.id.in_(prop_ids))
    return list(db().scalars(q))


def property_filter_ids():
    """Property IDs to show, honoring the header filter. None means all visible."""
    pid = selected_property_id()
    if pid:
        return [pid]
    prop_ids = services.visible_property_ids(me())
    return prop_ids


def selected_property_id():
    if "property" in request.args:
        session["property_filter"] = request.args.get("property") or None
    pid = session.get("property_filter")
    if pid and not services.can_see_property(me(), pid):
        pid = None
    return pid


def _in_visible(model, prop_ids):
    """Filter any model with a property_id column to what the user can see."""
    if prop_ids is None:
        return None
    return model.property_id.in_(prop_ids) if prop_ids else model.property_id.is_(None)


ENTITY_MODELS = {
    "property": Property, "building": Building, "floor": Floor, "unit": Unit,
    "location": Location, "asset": Asset, "work_order": WorkOrder, "vendor": Vendor,
    "pm_schedule": PMSchedule, "user": User,
}

ALLOWED_EXTENSIONS = {
    # images: shown as photos
    "png", "jpg", "jpeg", "gif", "webp",
    # documents
    "pdf", "doc", "docx", "xls", "xlsx", "csv", "txt", "rtf", "heic",
}
IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}


def check_parent(parent_type: str, parent_id: str, write: bool) -> bool:
    """Photos and documents inherit the visibility of the record they are attached to."""
    model = ENTITY_MODELS.get(parent_type)
    if model is None:
        return False
    record = db().get(model, parent_id)
    if record is None:
        return False
    if parent_type == "user":
        # Only administrators see or change other people's files; anyone can use their own.
        return me().role == "Administrator" or me().id == record.id
    if parent_type == "work_order":
        return services.can_edit_work_order(db(), me(), record) if write \
            else services.can_view_work_order(db(), me(), record)
    if parent_type in ("vendor",):
        return me().role in ("Administrator", "Manager")
    if parent_type == "pm_schedule":
        return me().role in ("Administrator", "Manager") and services.can_see_property(me(), record.property_id)
    prop_id = record.id if parent_type == "property" else record.property_id
    return services.can_see_property(me(), prop_id) and (not write or me().role != "Viewer")


def is_image(document) -> bool:
    return (document.file_name or "").rsplit(".", 1)[-1].lower() in IMAGE_EXTENSIONS


@bp.app_context_processor
def _photo_helpers():
    """Templates ask for an entity's newest photo to show as its thumbnail."""
    def thumb(parent_type, parent_id):
        if g.get("db") is None or not parent_id:
            return None
        docs = db().scalars(select(Document).where(
            Document.parent_type == parent_type, Document.parent_id == parent_id)
            .order_by(Document.uploaded_at.desc())).all()
        return next((d for d in docs if is_image(d)), None)
    return {"thumb": thumb, "is_photo": is_image, "nav_tree": _nav_tree(),
            "nav_open": _nav_open_ids()}


def _nav_tree():
    """The sidebar's location tree for the signed-in person, built once per request."""
    if g.get("db") is None or g.get("user") is None:
        return []
    if "nav_tree" not in g:
        g.nav_tree = _location_tree(me())
    return g.nav_tree


# Location pages whose ancestors should stay open in the sidebar tree.
_TREE_RECORDS = {
    "main.property_detail": ("property_id", Property), "main.building_detail": ("building_id", Building),
    "main.floor_detail": ("floor_id", Floor), "main.unit_detail": ("unit_id", Unit),
    "main.room_detail": ("room_id", Location), "main.asset_detail": ("asset_id", Asset),
    "main.work_order_detail": ("wo_id", WorkOrder), "main.pm_schedule_detail": ("schedule_id", PMSchedule),
}


def _nav_open_ids() -> set[str]:
    """Ids of the places above the page being shown, so the tree opens down to it."""
    if g.get("db") is None or g.get("user") is None or request.endpoint is None:
        return set()
    if request.endpoint == "main.browse":
        model = BROWSE_MODELS.get(request.view_args.get("kind"))
        record_id = request.view_args.get("record_id")
    elif request.endpoint in _TREE_RECORDS:
        arg, model = _TREE_RECORDS[request.endpoint]
        record_id = request.view_args.get(arg)
    else:
        return set()
    record = db().get(model, record_id) if model is not None and record_id else None
    if record is None:
        return set()
    return {ident for _label, _kind, ident in services.location_path(db(), record)}


def documents_for(parent_type: str, parent_id: str):
    return list(db().scalars(select(Document).where(
        Document.parent_type == parent_type, Document.parent_id == parent_id)
        .order_by(Document.uploaded_at.desc())))


def visible_work_orders_for(filter_column, value):
    """Work orders under a location record (rolled up), visible to the user."""
    q = services.visible_work_orders(me()).where(filter_column == value)
    return list(db().scalars(q.order_by(WorkOrder.due_date, WorkOrder.created_at.desc())))


def all_lookups():
    return {name: services.lookup_options(db(), name) for name in LOOKUP_LISTS}


def assignee_options():
    options = []
    for u in db().scalars(select(User).where(User.active.is_(True)).order_by(User.display_name)):
        options.append((f"user:{u.id}", f"Person: {u.display_name}"))
    for w in db().scalars(select(Workgroup).where(Workgroup.active.is_(True)).order_by(Workgroup.name)):
        options.append((f"workgroup:{w.id}", f"Workgroup: {w.name}"))
    for t in services.lookup_options(db(), "trade"):
        options.append((f"trade:{t.id}", f"Trade: {t.value}"))
    for v in db().scalars(select(Vendor).where(Vendor.active.is_(True)).order_by(Vendor.company_name)):
        options.append((f"vendor:{v.id}", f"Vendor: {v.company_name}"))
    return options


def parse_assignee(value):
    if not value or ":" not in value:
        return None
    kind, target = value.split(":", 1)
    return (kind, target) if kind in ("user", "workgroup", "trade", "vendor") else None


def visible_assets():
    q = select(Asset).where(Asset.active.is_(True)).order_by(Asset.name)
    prop_ids = services.visible_property_ids(me())
    if prop_ids is not None:
        q = q.where(Asset.property_id.in_(prop_ids))
    return list(db().scalars(q))


def visible_units():
    q = select(Unit).where(Unit.active.is_(True)).order_by(Unit.sort_key, Unit.unit_number)
    prop_ids = services.visible_property_ids(me())
    if prop_ids is not None:
        q = q.where(Unit.property_id.in_(prop_ids))
    return list(db().scalars(q))


def work_order_form_context(wo=None, prefill=None):
    return {
        "wo": wo,
        "prefill": prefill or {},
        "scopes": services.scope_choices(db(), me()),
        "tree": _location_tree(me()),
        "current_scope": services.choice_for(wo) if wo else (prefill or {}).get("where", ""),
        "assets": visible_assets(),
        "selected_asset_ids": [a.id for a in wo.assets] if wo else [x for x in [(prefill or {}).get("asset_id")] if x],
        "lookups": all_lookups(),
        "priorities": PRIORITIES,
        "checklist_templates": list(db().scalars(select(ChecklistTemplate).where(
            ChecklistTemplate.active.is_(True)))),
        "assignee_options": assignee_options(),
    }


def work_order_fields(form):
    data = {
        "where": field(form, "where"),
        "asset_ids": form.getlist("asset_ids"),
        "classification_id": field(form, "classification_id"),
        "priority": field(form, "priority"),
        "title": form.get("title", ""),
        "description": field(form, "description"),
        "requested_by": field(form, "requested_by"),
        "request_source_id": field(form, "request_source_id"),
        "condition_id": field(form, "condition_id"),
        "failure_mode_id": field(form, "failure_mode_id"),
        "action_id": field(form, "action_id"),
        "due_date": parse_date(form.get("due_date")),
        "tenant_entry_notes": field(form, "tenant_entry_notes"),
        "safety_flags": field(form, "safety_flags"),
        "permit_required": form.get("permit_required") == "on",
        "permit_number": field(form, "permit_number"),
        "checklist_template_id": field(form, "checklist_template_id"),
        "assignments": [],
    }
    chosen = parse_assignee(field(form, "assignee"))
    if chosen:
        data["assignments"].append(chosen)
    return data


def _fail(message: str):
    db().rollback()
    flash(message, "error")


def _where_label(record) -> str:
    return " > ".join(label for label, _kind, _id in services.location_path(db(), record))


# ---------------------------------------------------------------------------
# Session and dashboard
# ---------------------------------------------------------------------------

PUBLIC_ENDPOINTS = {
    "main.login", "main.logout", "main.public_request_form", "main.public_request_by_code",
    "main.public_request_submit", "main.public_request_thanks",
    "main.act_as",  # development switcher; it refuses unless MMB_DEV_SWITCHER=1
}
LOCAL_ADDRESSES = ("127.0.0.1", "::1")
SETUP_FAILURE_KEY = "__setup_code__"  # wrong setup codes share the same lockout counter


@bp.before_app_request
def require_sign_in():
    """Everything except the public request form and the sign-in page needs a signed-in person."""
    if request.endpoint is None or request.endpoint in PUBLIC_ENDPOINTS or request.endpoint == "static":
        return None
    if me() is None:
        return redirect(url_for("main.login", next=request.full_path))
    return None


def _safe_next(target: str | None) -> str | None:
    """Only sends people to a page inside this app after sign-in."""
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return None


# Failed sign-ins are counted per sign-in name. After MAX_FAILURES within LOCK_WINDOW, the name is
# refused for LOCK_MINUTES. The count is kept in this process, so it restarts with the app.
MAX_FAILURES = 5
LOCK_MINUTES = 15
_failures: dict[str, list[float]] = {}
_failures_lock = threading.Lock()


def _recent_failures(name: str) -> list[float]:
    now = time.monotonic()
    window = LOCK_MINUTES * 60
    with _failures_lock:
        kept = [t for t in _failures.get(name, []) if now - t < window]
        if kept:
            _failures[name] = kept
        else:
            _failures.pop(name, None)
        return kept


def _is_locked(name: str) -> bool:
    return len(_recent_failures(name)) >= MAX_FAILURES


def _record_failure(name: str) -> None:
    with _failures_lock:
        _failures.setdefault(name, []).append(time.monotonic())


def _clear_failures(name: str) -> None:
    with _failures_lock:
        _failures.pop(name, None)


@bp.route("/login", methods=["GET", "POST"])
def login():
    # No password exists yet. A local install sets up the first sign-in from the computer it runs on.
    # A hosted install has no local screen, so it offers the setup only when MMB_SETUP_CODE is set,
    # and then the form asks for that code. Once any password exists, setup closes for good.
    hosted = bool(current_app.config.get("HOSTED"))
    setup_code = current_app.config.get("SETUP_CODE") or ""
    no_passwords = db().scalar(select(sa_func.count(User.id)).where(User.password_hash.is_not(None))) == 0
    first_run = no_passwords and (setup_code != "" if hosted else True)
    nobody_yet = first_run and db().scalar(select(sa_func.count(User.id))) == 0  # empty database
    error = None
    if no_passwords and hosted and not setup_code:
        error = ("No sign-in has been set up yet. Set MMB_SETUP_CODE on the server and restart the app, "
                 "or create the first sign-in with the set-sign-in command on the server.")
    if first_run and not hosted and request.remote_addr not in LOCAL_ADDRESSES:
        abort(403)  # the first sign-in is set up from the computer the app runs on
    if request.method == "POST":
        if first_run:
            user = db().get(User, request.form.get("user_id") or "")
            try:
                if hosted:
                    if _is_locked(SETUP_FAILURE_KEY):
                        raise ValueError(f"Too many wrong setup codes. Wait {LOCK_MINUTES} minutes and try again.")
                    if not hmac.compare_digest(request.form.get("setup_code", "").strip(), setup_code):
                        _record_failure(SETUP_FAILURE_KEY)
                        raise ValueError("The setup code is not right.")
                    _clear_failures(SETUP_FAILURE_KEY)
                if not nobody_yet and (user is None or not user.active):
                    raise ValueError("Choose the person who will sign in.")
                if request.form.get("password") != request.form.get("confirm"):
                    raise ValueError("The two passwords don't match.")
                if nobody_yet:
                    # Empty database: there is no one to choose, so the form creates the first administrator.
                    name = (request.form.get("display_name") or "").strip()
                    if not name:
                        raise ValueError("Enter your name.")
                    user = User(display_name=name, role="Administrator", active=True)
                    db().add(user)
                    db().flush()
                services.set_sign_in(user, request.form.get("login_name") or "", request.form.get("password"))
                db().commit()
                flash("Sign-in is set up. Sign in with the new password.", "ok")
                return redirect(url_for("main.login"))
            except ValueError as exc:
                db().rollback()
                error = str(exc)
        else:
            name = (request.form.get("login_name", "") or "").strip().lower()
            if name and _is_locked(name):
                error = (f"Too many failed attempts for this sign-in name. Wait {LOCK_MINUTES} minutes "
                         "and try again.")
            else:
                user = services.authenticate(db(), request.form.get("login_name", ""), request.form.get("password", ""))
                if user is not None:
                    _clear_failures(name)
                    session.clear()
                    session["user_id"] = user.id
                    session.permanent = bool(current_app.config.get("HOSTED"))  # hosted sessions expire
                    return redirect(_safe_next(request.args.get("next")) or url_for("main.dashboard"))
                if name:
                    _record_failure(name)
                error = "That sign-in name and password don't match."
    people = list(db().scalars(select(User).where(User.active.is_(True)).order_by(User.display_name))) \
        if first_run else []
    return render_template("login.html", first_run=first_run, people=people, error=error, hosted=hosted,
                           nobody_yet=nobody_yet,
                           login_name=request.form.get("login_name", "") if request.method == "POST" else "")


@bp.post("/logout")
def logout():
    session.pop("user_id", None)
    return redirect(url_for("main.login"))


@bp.post("/act-as")
def act_as():
    """Development switcher: work as any person without signing in. Only when MMB_DEV_SWITCHER=1."""
    if not current_app.config.get("DEV_SWITCHER"):
        abort(404)
    user_id = request.form.get("user_id")
    if user_id and db().get(User, user_id):
        session["user_id"] = user_id
    return redirect(url_for("main.dashboard"))


PAGE_SIZE = 50


class Page:
    """One page of a list view. Previous/next links keep the other filters in the URL."""

    def __init__(self, items, total, number, param, per_page=PAGE_SIZE):
        self.items = items
        self.total = total
        self.per_page = per_page
        self.pages = max(1, (total + per_page - 1) // per_page)
        self.number = number
        self.param = param
        self.start = (number - 1) * per_page + 1 if total else 0
        self.end = min(number * per_page, total)
        self.prev_url = self._url(number - 1) if number > 1 else None
        self.next_url = self._url(number + 1) if number < self.pages else None

    def _url(self, n):
        args = request.args.to_dict()
        args[self.param] = str(n)
        return url_for(request.endpoint, **(request.view_args or {}), **args)


def _requested_page(param: str) -> int:
    try:
        return max(1, int(request.args.get(param, 1)))
    except (TypeError, ValueError):
        return 1


def paginate_query(query, param="page", per_page=PAGE_SIZE) -> Page:
    """Pages a SQL query. Only the rows on the requested page are loaded."""
    total = db().scalar(select(sa_func.count()).select_from(query.order_by(None).subquery())) or 0
    pages = max(1, (total + per_page - 1) // per_page)
    number = min(_requested_page(param), pages)
    items = list(db().scalars(query.offset((number - 1) * per_page).limit(per_page)))
    return Page(items, total, number, param, per_page)


def paginate_list(rows: list, param="page", per_page=PAGE_SIZE) -> Page:
    """Pages a list that is already in memory."""
    total = len(rows)
    pages = max(1, (total + per_page - 1) // per_page)
    number = min(_requested_page(param), pages)
    return Page(rows[(number - 1) * per_page: number * per_page], total, number, param, per_page)


@bp.get("/")
def dashboard():
    pid = selected_property_id()
    data = services.technician_dashboard(db(), me(), pid)
    prop_ids = [pid] if pid else services.visible_property_ids(me())
    expiring = services.expiring_items(db(), prop_ids)
    open_visible = services.visible_work_orders(me(), pid).where(WorkOrder.status.in_(OPEN_STATUSES))
    emergencies = list(db().scalars(open_visible.where(WorkOrder.priority == "Emergency")
                                    .order_by(WorkOrder.created_at.desc()).limit(5)))
    counts = {
        "emergency": db().scalar(select(sa_func.count()).select_from(
            open_visible.where(WorkOrder.priority == "Emergency").subquery())) or 0,
        "overdue": len(data["overdue"]),
        "due_week": len(data["due_week"]),
    }
    attention = list({wo.id: wo for wo in emergencies + data["overdue"]}.values())[:6]
    setup = None
    if me().role in ("Administrator", "Manager"):
        def count_in(model):
            q = select(sa_func.count()).select_from(model)
            if prop_ids is not None:
                q = q.where(model.property_id.in_(prop_ids))
            return db().scalar(q) or 0
        setup = [
            ("Add the places in your building", count_in(Location) > 0, url_for("main.hierarchy")),
            ("Add the units", count_in(Unit) > 0, url_for("main.units")),
            ("Add the equipment", count_in(Asset) > 0, url_for("main.assets")),
            ("Set up recurring maintenance", count_in(PMSchedule) > 0, url_for("main.pm_schedules")),
        ]
        setup = None if all(done for _label, done, _url in setup) else setup
    return render_template(
        "dashboard.html", data=data, expiring=expiring, selected=pid,
        properties=visible_properties(), counts=counts, attention=attention, setup=setup,
        users=list(db().scalars(select(User).where(User.active.is_(True)).order_by(User.display_name))),
    )


@bp.get("/owner-summary")
def owner_summary():
    """A one-page monthly summary for owners. Print it, or save it as a PDF from the browser."""
    require_manager()
    pid = selected_property_id()
    try:
        start = dt.datetime.strptime(request.args.get("month") or "", "%Y-%m").date().replace(day=1)
    except ValueError:
        start = services.local_today().replace(day=1)
    prev_month = (start - dt.timedelta(days=1)).replace(day=1)
    next_month = (start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return render_template(
        "owner_summary.html", data=services.owner_summary(db(), me(), pid, start), start=start,
        selected=pid, properties=visible_properties(),
        prev_month=prev_month.strftime("%Y-%m"), next_month=next_month.strftime("%Y-%m"),
        this_month=services.local_today().replace(day=1).strftime("%Y-%m"),
    )


# ---------------------------------------------------------------------------
# Location hierarchy: tree and levels
# ---------------------------------------------------------------------------

def _open_counts(user):
    """Open work order counts keyed by each location level, rolled up."""
    counts = {"building": {}, "floor": {}, "unit": {}, "location": {}}
    for wo in db().scalars(services.visible_work_orders(user).where(WorkOrder.status.in_(OPEN_STATUSES))):
        for level in counts:
            key = getattr(wo, f"{level}_id")
            if key:
                counts[level][key] = counts[level].get(key, 0) + 1
    return counts


def _asset_counts():
    counts = {"property": {}, "building": {}, "floor": {}, "unit": {}, "location": {}}
    for a in visible_assets():
        counts["property"][a.property_id] = counts["property"].get(a.property_id, 0) + 1
        for level in ("building", "floor", "unit", "location"):
            key = getattr(a, f"{level}_id")
            if key:
                counts[level][key] = counts[level].get(key, 0) + 1
    return counts


@bp.get("/locations")
def hierarchy():
    """The navigable tree: Property → Building → Floor → Unit → Room."""
    props = visible_properties()
    open_counts = _open_counts(me())
    asset_counts = _asset_counts()
    tree = []
    for prop in props:
        buildings = list(db().scalars(select(Building).where(
            Building.property_id == prop.id, Building.active.is_(True)).order_by(Building.name)))
        building_nodes = []
        for building in buildings:
            floors = list(db().scalars(select(Floor).where(
                Floor.building_id == building.id, Floor.active.is_(True)).order_by(Floor.level, Floor.name)))
            floor_nodes = []
            for floor in floors:
                units = list(db().scalars(select(Unit).where(
                    Unit.floor_id == floor.id, Unit.active.is_(True)).order_by(Unit.sort_key, Unit.unit_number)))
                unit_nodes = []
                for unit in units:
                    unit_nodes.append({
                        "unit": unit,
                        "rooms": list(db().scalars(select(Location).where(
                            Location.unit_id == unit.id, Location.active.is_(True)).order_by(Location.name))),
                        "open": open_counts["unit"].get(unit.id, 0),
                        "assets": asset_counts["unit"].get(unit.id, 0),
                    })
                common = list(db().scalars(select(Location).where(
                    Location.floor_id == floor.id, Location.unit_id.is_(None),
                    Location.active.is_(True)).order_by(Location.name)))
                floor_nodes.append({
                    "floor": floor,
                    "rooms": common,
                    "common": [{"room": r, "open": open_counts["location"].get(r.id, 0),
                                "assets": asset_counts["location"].get(r.id, 0)} for r in common],
                    "units": unit_nodes,
                    "open": open_counts["floor"].get(floor.id, 0),
                    "assets": asset_counts["floor"].get(floor.id, 0),
                })
            building_nodes.append({
                "building": building,
                "floors": floor_nodes,
                "open": open_counts["building"].get(building.id, 0),
                "assets": asset_counts["building"].get(building.id, 0),
            })
        tree.append({
            "prop": prop,
            "buildings": building_nodes,
            "open": sum(n["open"] for n in building_nodes),
            "assets": asset_counts["property"].get(prop.id, 0),
        })
    assets_at = {}
    for a in visible_assets():
        for level in ("location", "unit", "floor", "building"):
            key = getattr(a, f"{level}_id")
            if key:
                assets_at.setdefault(key, []).append(a)
                break
    return render_template(
        "hierarchy.html", tree=tree, assets_at=assets_at, can_manage=me().role in ("Administrator", "Manager"),
        inactive=_inactive_places(), layout_buildings=_layout_buildings(),
        properties=props, buildings=list(db().scalars(select(Building).where(
            Building.active.is_(True)).order_by(Building.name))),
        floors=list(db().scalars(select(Floor).where(Floor.active.is_(True)).order_by(Floor.level, Floor.name))),
        units=visible_units(), scope_options=services.scope_choices(db(), me()),
        room_types=services.lookup_options(db(), "location_type"),
    )


def _inactive_places() -> list[tuple[str, str, str]]:
    """Deactivated places, as (kind, name, link). They are hidden from the tree, so this
    is how they are found again to reactivate them."""
    prop_ids = services.visible_property_ids(me())

    def scoped(q, col):
        return q if prop_ids is None else q.where(col.in_(prop_ids))

    rows = []
    for prop in db().scalars(scoped(select(Property).where(Property.active.is_(False))
                                    .order_by(Property.name), Property.id)):
        rows.append(("Property", prop.name, url_for("main.property_detail", property_id=prop.id)))
    for b in db().scalars(scoped(select(Building).where(Building.active.is_(False))
                                 .order_by(Building.name), Building.property_id)):
        rows.append(("Building", b.name, url_for("main.building_detail", building_id=b.id)))
    for f in db().scalars(scoped(select(Floor).where(Floor.active.is_(False))
                                 .order_by(Floor.name), Floor.property_id)):
        rows.append(("Floor", f.name, url_for("main.floor_detail", floor_id=f.id)))
    for u in db().scalars(scoped(select(Unit).where(Unit.active.is_(False))
                                 .order_by(Unit.sort_key, Unit.unit_number), Unit.property_id)):
        rows.append(("Unit", f"Unit {u.unit_number}", url_for("main.unit_detail", unit_id=u.id)))
    for r in db().scalars(scoped(select(Location).where(Location.active.is_(False))
                                 .order_by(Location.name), Location.property_id)):
        rows.append(("Room", r.name, url_for("main.room_detail", room_id=r.id)))
    return rows


def _layout_buildings():
    """The pilot's main building (Ranstead layout). Shown to administrators only."""
    if me().role != "Administrator":
        return []
    return list(db().scalars(select(Building).where(
        Building.name == layout.BUILDING_NAME, Building.active.is_(True)).order_by(Building.name)))


@bp.post("/properties")
def create_property():
    """Adds a property. Every property needs a name and a street address."""
    require_admin()
    name = (request.form.get("name") or "").strip()
    address = (request.form.get("address") or "").strip()
    if not name or not address:
        _fail("Enter both a property name and its address.")
        return redirect(url_for("main.hierarchy"))
    prop = Property(name=name, address=address, active=True,
                    code=services.property_code_for(db(), request.form.get("code"), name),
                    portfolio_id=field(request.form, "portfolio_id"))
    db().add(prop)
    db().commit()
    flash(f"Property {name} added.", "ok")
    return redirect(url_for("main.property_detail", property_id=prop.id))


@bp.get("/business-units")
def business_units():
    require_admin()
    units = list(db().scalars(select(Portfolio).order_by(Portfolio.name)))
    props = list(db().scalars(select(Property).where(Property.active.is_(True)).order_by(Property.name)))
    return render_template("business_units.html", units=units, props=props)


@bp.post("/business-units")
def create_business_unit():
    require_admin()
    name = (request.form.get("name") or "").strip()
    if not name:
        _fail("Enter a name for the business unit.")
    elif db().scalar(select(Portfolio.id).where(Portfolio.name == name)):
        _fail("A business unit with that name already exists.")
    else:
        db().add(Portfolio(name=name))
        db().commit()
        flash("Business unit added.", "ok")
    return redirect(url_for("main.business_units"))


@bp.post("/business-units/assign")
def assign_business_unit():
    require_admin()
    prop = db().get(Property, request.form.get("property_id") or "")
    if prop is None:
        abort(404)
    prop.portfolio_id = field(request.form, "portfolio_id")
    db().commit()
    flash(f"{prop.name} saved.", "ok")
    return redirect(url_for("main.business_units"))


@bp.post("/buildings")
def create_building():
    require_manager()
    prop_id = request.form.get("property_id")
    name = (request.form.get("name") or "").strip()
    if not name or not services.can_see_property(me(), prop_id):
        _fail("Enter a building name and a property you can access.")
    else:
        db().add(Building(property_id=prop_id, name=name,
                          year_built=int(request.form["year_built"]) if (request.form.get("year_built") or "").strip() else None))
        db().commit()
        flash("Building added.", "ok")
    return redirect(url_for("main.hierarchy"))


@bp.post("/floors")
def create_floor():
    require_manager()
    building = db().get(Building, request.form.get("building_id"))
    name = (request.form.get("name") or "").strip()
    if building is None or not name or not services.can_see_property(me(), building.property_id):
        _fail("Choose a building and enter a floor name.")
    else:
        level_text = (request.form.get("level") or "").strip()
        db().add(Floor(property_id=building.property_id, building_id=building.id, name=name,
                       level=int(level_text) if level_text.lstrip("-").isdigit() else None))
        db().commit()
        flash("Floor added.", "ok")
    return redirect(url_for("main.hierarchy"))


@bp.post("/units")
def create_unit():
    require_manager()
    floor = db().get(Floor, request.form.get("floor_id"))
    number = (request.form.get("unit_number") or "").strip()
    if floor is None or not number or not services.can_see_property(me(), floor.property_id):
        _fail("Choose a floor and enter a unit number.")
    else:
        unit = Unit(property_id=floor.property_id, floor_id=floor.id, unit_number=number,
                    occupancy_status="Vacant")
        db().add(unit)
        try:
            db().commit()
            flash(f"Unit {number} added.", "ok")
        except Exception:
            _fail(f"Unit {number} already exists in this property.")
    return redirect(url_for("main.hierarchy"))


@bp.post("/rooms")
def create_room():
    require_manager()
    scope_value = request.form.get("where", "")
    name = (request.form.get("name") or "").strip()
    try:
        if not name:
            raise ValueError("Enter a room name.")
        level, target = scope_value.split(":", 1)
        if level == "floor":
            floor = db().get(Floor, target)
            if floor is None:
                raise ValueError("Choose a floor.")
            prop_id = floor.property_id
            room = Location(property_id=prop_id, floor_id=floor.id, unit_id=None)
        elif level == "unit":
            unit = db().get(Unit, target)
            if unit is None:
                raise ValueError("Choose a unit.")
            prop_id = unit.property_id
            room = Location(property_id=prop_id, floor_id=unit.floor_id, unit_id=unit.id)
        else:
            raise ValueError("Rooms go on a floor or inside a unit.")
        if not services.can_see_property(me(), prop_id):
            raise ValueError("You don't have access to that property.")
        room.name = name
        room.location_type = request.form.get("location_type") or "Room"
        db().add(room)
        db().commit()
        flash("Room added.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.hierarchy"))


@bp.get("/buildings/<building_id>")
def building_detail(building_id):
    building = db().get(Building, building_id)
    if building is None or not services.can_see_property(me(), building.property_id):
        abort(404)
    floors = list(db().scalars(select(Floor).where(Floor.building_id == building.id)
                               .order_by(Floor.level, Floor.name)))
    assets = [a for a in visible_assets() if a.building_id == building.id]
    return render_template(
        "building_detail.html", building=building, floors=floors, assets=assets,
        orders=visible_work_orders_for(WorkOrder.building_id, building.id),
        documents=documents_for("building", building.id), can_edit=me().role != "Viewer",
        path=services.location_path(db(), building), scope_options=None,
    )


@bp.get("/floors/<floor_id>")
def floor_detail(floor_id):
    floor = db().get(Floor, floor_id)
    if floor is None or not services.can_see_property(me(), floor.property_id):
        abort(404)
    units = list(db().scalars(select(Unit).where(Unit.floor_id == floor.id).order_by(Unit.sort_key, Unit.unit_number)))
    rooms = list(db().scalars(select(Location).where(
        Location.floor_id == floor.id, Location.unit_id.is_(None)).order_by(Location.name)))
    assets = [a for a in visible_assets() if a.floor_id == floor.id and a.unit_id is None and a.location_id is None]
    schedules = list(db().scalars(select(PMSchedule).where(PMSchedule.floor_id == floor.id)))
    return render_template(
        "floor_detail.html", floor=floor, units=units, rooms=rooms, assets=assets,
        schedules=schedules, orders=visible_work_orders_for(WorkOrder.floor_id, floor.id),
        documents=documents_for("floor", floor.id), can_edit=me().role != "Viewer",
        path=services.location_path(db(), floor), open_by_unit={
            u.id: len(visible_work_orders_for(WorkOrder.unit_id, u.id)) for u in units},
    )


@bp.get("/rooms/<room_id>")
def room_detail(room_id):
    room = db().get(Location, room_id)
    if room is None or not services.can_see_property(me(), room.property_id):
        abort(404)
    assets = [a for a in visible_assets() if a.location_id == room.id]
    schedules = list(db().scalars(select(PMSchedule).where(PMSchedule.location_id == room.id)))
    return render_template(
        "room_detail.html", room=room, assets=assets, schedules=schedules,
        orders=visible_work_orders_for(WorkOrder.location_id, room.id),
        documents=documents_for("location", room.id), can_edit=me().role != "Viewer",
        path=services.location_path(db(), room),
        scopes=[o for o in services.scope_choices(db(), me()) if o[0].startswith(("floor:", "unit:"))],
        room_types=services.lookup_options(db(), "location_type"),
    )


@bp.get("/properties/<property_id>")
def property_detail(property_id):
    prop = db().get(Property, property_id)
    if prop is None or not services.can_see_property(me(), property_id):
        abort(404)
    buildings = list(db().scalars(select(Building).where(Building.property_id == prop.id).order_by(Building.name)))
    assets = [a for a in visible_assets() if a.property_id == prop.id and a.building_id is None]
    return render_template(
        "property_detail.html", prop=prop, buildings=buildings, assets=assets,
        orders=visible_work_orders_for(WorkOrder.property_id, prop.id),
        documents=documents_for("property", prop.id), can_edit=me().role != "Viewer",
        path=[(prop.name, "property", prop.id)],
    )


@bp.get("/pm/<schedule_id>")
def pm_schedule_detail(schedule_id):
    require_manager()
    schedule = db().get(PMSchedule, schedule_id)
    if schedule is None or not services.can_see_property(me(), schedule.property_id):
        abort(404)
    orders = list(db().scalars(select(WorkOrder).where(WorkOrder.source_pm_schedule_id == schedule.id)
                               .order_by(WorkOrder.created_at.desc()).limit(50)))
    return render_template(
        "pm_schedule_detail.html", schedule=schedule, orders=orders,
        documents=documents_for("pm_schedule", schedule.id), can_edit=True,
        assets=visible_assets(), path=services.location_path(db(), schedule),
        intervals=INTERVAL_UNITS, priorities=PRIORITIES, seasons=SEASON_CHOICES,
        checklist_templates=_active_checklists(schedule.property_id),
        current_months=schedule.run_months() or frozenset(),
    )


@bp.get("/users/<user_id>")
def user_detail(user_id):
    target = db().get(User, user_id)
    if target is None or not (me().role == "Administrator" or me().id == target.id):
        abort(404)
    choice = costs.period_from_args(request.args)
    orders = costs.scope_work_orders(db(), me(), person_id=target.id)
    report = costs.cost_report(db(), orders, choice) if can_see_costs() else None
    return render_template(
        "user_detail.html", target=target, documents=documents_for("user", target.id),
        can_edit=me().role == "Administrator" or me().id == target.id,
        orders=orders, choice=choice, report=report, can_costs=can_see_costs(),
        is_admin=me().role == "Administrator",
    )


# ---------------------------------------------------------------------------
# Work orders
# ---------------------------------------------------------------------------

@bp.get("/work-orders")
def work_orders():
    pid = selected_property_id()
    q = services.visible_work_orders(me(), pid)
    filters = {
        "status": request.args.get("status") or "",
        "priority": request.args.get("priority") or "",
        "classification": request.args.get("classification") or "",
        "occupancy": request.args.get("occupancy") or "",
        "mine": request.args.get("mine") == "1",
    }
    if filters["status"]:
        q = q.where(WorkOrder.status == filters["status"])
    elif request.args.get("open") == "1":
        q = q.where(WorkOrder.status.in_(OPEN_STATUSES))
    today = services.local_today()
    if request.args.get("overdue") == "1":
        q = q.where(WorkOrder.status.in_(OPEN_STATUSES), WorkOrder.due_date < today)
    if request.args.get("due") == "week":
        q = q.where(WorkOrder.status.in_(OPEN_STATUSES), WorkOrder.due_date >= today,
                    WorkOrder.due_date <= today + dt.timedelta(days=7))
    if filters["priority"]:
        q = q.where(WorkOrder.priority == filters["priority"])
    if filters["classification"]:
        q = q.where(WorkOrder.classification_id == filters["classification"])
    if filters["occupancy"]:
        q = q.where(WorkOrder.occupancy_at_creation == filters["occupancy"])
    if filters["mine"]:
        q = q.where(WorkOrder.id.in_(services._current_assignment_work_order_ids(me())))
    q = listing.apply_sort("work_orders", q, request.args, [WorkOrder.due_date, WorkOrder.created_at.desc()])
    page = paginate_query(q)
    shown = listing.shown_columns(db(), me(), "work_orders")
    editable = {wo.id for wo in page.items if services.can_edit_work_order(db(), me(), wo)}
    return render_template(
        "work_orders.html", page=page, orders=page.items, filters=filters, selected=pid,
        properties=visible_properties(), lookups=all_lookups(),
        priorities=PRIORITIES, statuses=WORK_ORDER_STATUSES,
        shown=shown, headers=listing.header_cells("work_orders", shown, request.args, "main.work_orders"),
        column_choices=listing.choices("work_orders"), editable=editable,
    )


@bp.post("/work-orders/bulk")
def bulk_work_orders():
    """Saves inline cell edits on every row, then applies the bulk fields to the ticked rows."""
    require_writer()
    f = request.form
    selected = set(f.getlist("ids"))
    bulk_status = f.get("bulk_status", "")
    bulk_priority = f.get("bulk_priority", "")
    bulk_due = f.get("bulk_due", "").strip()
    close_notes = (f.get("close_notes") or "").strip()
    done, problems = 0, []
    for wo_id in f.getlist("rows"):
        wo = db().get(WorkOrder, wo_id)
        if wo is None or not services.can_view_work_order(db(), me(), wo):
            continue
        changes: dict = {}
        if f.get(f"inline_status_{wo_id}") not in (None, wo.status):
            changes["status"] = f.get(f"inline_status_{wo_id}")
        if f.get(f"inline_priority_{wo_id}") not in (None, wo.priority):
            changes["priority"] = f.get(f"inline_priority_{wo_id}")
        if f.get(f"inline_due_{wo_id}") is not None:
            due = parse_date(f.get(f"inline_due_{wo_id}"))
            if due != wo.due_date:
                changes["due_date"] = due
        if wo_id in selected:
            if bulk_status:
                changes["status"] = bulk_status
            if bulk_priority:
                changes["priority"] = bulk_priority
            if bulk_due:
                changes["due_date"] = parse_date(bulk_due)
        close = wo_id in selected and bool(close_notes)
        if close:
            changes.pop("status", None)  # closing sets the status itself
        if not changes and not close:
            continue
        if not services.can_edit_work_order(db(), me(), wo):
            problems.append(f"{wo.number}: you cannot change this work order.")
            continue
        try:
            if changes:
                services.update_work_order(db(), wo, me(), changes)
            if close:
                services.complete_work_order(db(), wo, close_notes, me())
            db().commit()
            done += 1
        except ValueError as exc:
            db().rollback()
            problems.append(f"{wo.number}: {exc}")
    if done:
        flash(f"Saved changes to {done} work order{'s' if done != 1 else ''}.", "ok")
    for problem in problems[:8]:
        flash(problem, "error")
    if len(problems) > 8:
        flash(f"{len(problems) - 8} more could not be changed.", "error")
    return redirect(_safe_next(f.get("next")) or url_for("main.work_orders"))


@bp.post("/lists/<list_key>/columns")
def save_list_columns(list_key):
    """Saves which columns this person sees on a list screen. Only the person's own choice changes."""
    if list_key not in listing.LISTS:
        abort(404)
    try:
        if request.form.get("reset"):
            listing.reset_shown_columns(db(), me(), list_key)
            flash("Columns reset to the default.", "ok")
        else:
            listing.save_shown_columns(db(), me(), list_key, request.form.getlist("col"))
            flash("Columns saved.", "ok")
        db().commit()
    except ValueError as exc:
        _fail(str(exc))
    return redirect(_safe_next(request.form.get("next")) or url_for("main.work_orders"))


@bp.route("/work-orders/new", methods=["GET", "POST"])
def new_work_order():
    require_writer()
    # A code from a scan: the new work order gets that code, so the next scan opens it.
    code = (request.values.get("code") or "").strip()
    if request.method == "POST":
        data = work_order_fields(request.form)
        try:
            if code and services.find_code(db(), code) is not None:
                raise ValueError("That code is already linked to a record.")
            wo = services.create_work_order(db(), data, me())
            db().flush()
            if code:
                services.attach_code(db(), me(), code, "work_order", wo.id)
            db().commit()
            flash(f"Created {wo.number}." + (" The code is linked to it." if code else ""), "ok")
            return redirect(url_for("main.work_order_detail", wo_id=wo.id))
        except ValueError as exc:
            db().rollback()
            _fail(str(exc))
    prefill = {"where": request.args.get("where") or "", "asset_id": request.args.get("asset")}
    return render_template("work_order_form.html", code=code, **work_order_form_context(prefill=prefill))


@bp.get("/work-orders/<wo_id>")
def work_order_detail(wo_id):
    wo = db().get(WorkOrder, wo_id)
    if wo is None or not services.can_view_work_order(db(), me(), wo):
        abort(404)
    history = list(db().scalars(select(ChangeHistory).where(
        ChangeHistory.table_name == "work_orders", ChangeHistory.record_id == wo.id)
        .order_by(ChangeHistory.changed_at.desc())))
    total_minutes = sum(t.minutes for t in wo.time_entries)
    my_timer_here = services.running_timer(db(), me(), wo)
    my_timer_any = services.running_timer(db(), me())
    return render_template(
        "work_order_detail.html", wo=wo, can_edit=services.can_edit_work_order(db(), me(), wo),
        checklist_templates=_active_checklists(wo.property_id),
        history=history, total_minutes=total_minutes,
        my_timer_here=my_timer_here,
        my_timer_elsewhere=my_timer_any if my_timer_any and not my_timer_here else None,
        **_work_order_cost_context(wo),
        documents=documents_for("work_order", wo.id),
        assignee_options=assignee_options(), statuses=WORK_ORDER_STATUSES,
        results=CHECKLIST_RESULTS, path=services.location_path(db(), wo),
    )


@bp.route("/work-orders/<wo_id>/edit", methods=["GET", "POST"])
def edit_work_order(wo_id):
    wo = db().get(WorkOrder, wo_id)
    if wo is None or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    if request.method == "POST":
        f = request.form
        changes = {
            "title": (f.get("title") or "").strip() or wo.title,
            "description": field(f, "description"),
            "priority": field(f, "priority") or wo.priority,
            "due_date": parse_date(f.get("due_date")),
            "requested_by": field(f, "requested_by"),
            "request_source_id": field(f, "request_source_id"),
            "condition_id": field(f, "condition_id"),
            "failure_mode_id": field(f, "failure_mode_id"),
            "action_id": field(f, "action_id"),
            "safety_flags": field(f, "safety_flags"),
            "permit_required": f.get("permit_required") == "on",
            "permit_number": field(f, "permit_number"),
        }
        if wo.occupancy_at_creation == "Leased":
            changes["tenant_entry_notes"] = field(f, "tenant_entry_notes")
        # PM classification is set by the schedule; only administrators can change it.
        if me().role == "Administrator" and field(f, "classification_id"):
            changes["classification_id"] = field(f, "classification_id")
        try:
            assets = services.load_assets(db(), services.asset_ids_from(f), wo.property_id)
            changes["assets"] = assets
            changes["asset_id"] = assets[0].id if assets else None
            services.edit_work_order(db(), wo, changes, me(), field(f, "reason"))
            db().commit()
            flash("Work order updated.", "ok")
            return redirect(url_for("main.work_order_detail", wo_id=wo.id))
        except ValueError as exc:
            _fail(str(exc))
    return render_template("work_order_form.html", **work_order_form_context(wo=wo))


@bp.post("/work-orders/<wo_id>/status")
def change_status(wo_id):
    wo = db().get(WorkOrder, wo_id)
    if wo is None or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    try:
        services.set_status(db(), wo, request.form.get("status", ""), me(), field(request.form, "reason"))
        db().commit()
        flash(f"Status set to {wo.status}.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.work_order_detail", wo_id=wo.id))


@bp.post("/work-orders/<wo_id>/complete")
def complete_work_order(wo_id):
    wo = db().get(WorkOrder, wo_id)
    if wo is None or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    try:
        services.complete_work_order(
            db(), wo, request.form.get("completion_notes", ""), me(),
            signed_off=request.form.get("signed_off") == "on")
        db().commit()
        flash(f"{wo.number} completed.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.work_order_detail", wo_id=wo.id))


@bp.post("/work-orders/<wo_id>/assign")
def assign_work_order(wo_id):
    wo = db().get(WorkOrder, wo_id)
    if wo is None or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    chosen = parse_assignee(request.form.get("assignee"))
    if not chosen:
        _fail("Choose who to assign this to.")
    else:
        services.reassign(db(), wo, chosen[0], chosen[1], me())
        db().commit()
        flash("Assignment updated.", "ok")
    return redirect(url_for("main.work_order_detail", wo_id=wo.id))


@bp.post("/work-orders/<wo_id>/checklist-template")
def add_work_order_checklist(wo_id):
    wo = db().get(WorkOrder, wo_id)
    if wo is None or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    try:
        services.add_checklist_to_work_order(db(), wo, request.form.get("template_id"))
        db().commit()
        flash("Checklist added to the work order.", "ok")
    except ValueError as exc:
        db().rollback()
        flash(str(exc), "error")
    return redirect(url_for("main.work_order_detail", wo_id=wo.id) + "#tab-checklist")


@bp.post("/work-orders/<wo_id>/checklist/<item_id>")
def checklist_result(wo_id, item_id):
    wo = db().get(WorkOrder, wo_id)
    item = db().get(WorkOrderChecklistItem, item_id)
    if wo is None or item is None or item.work_order_id != wo.id \
            or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    if wo.status == "Completed":
        _fail("This work order is completed. Reopen it to change checklist items.")
    else:
        services.set_checklist_item_done(db(), item, request.form.get("done") == "1", me())
        db().commit()
    return redirect(url_for("main.work_order_detail", wo_id=wo.id) + "#tab-checklist")


@bp.get("/costs")
def cost_report_page():
    """Costs by period across every property the user can see, optionally one property."""
    require_manager()
    pid = selected_property_id()
    choice = costs.period_from_args(request.args)
    report = costs.cost_report(db(), costs.scope_work_orders(db(), me(), property_id=pid), choice)
    props = visible_properties()
    prop_costs = report.cost_by("property_id")
    buildings = [b for b in db().scalars(select(Building).where(Building.active.is_(True))
                                          .order_by(Building.name))
                 if services.can_see_property(me(), b.property_id) and (not pid or b.property_id == pid)]
    building_costs = report.cost_by("building_id")
    return render_template(
        "costs.html", report=report, choice=choice, periods=costs.PERIOD_CHOICES,
        properties=props, selected=pid, property_costs=[(p, prop_costs.get(p.id, 0.0)) for p in props],
        building_costs=[(b, building_costs.get(b.id, 0.0)) for b in buildings],
    )


def _work_order_cost_context(wo) -> dict:
    """Labor by person, vendor invoices and miscellaneous costs for the work order's costs card."""
    if not can_see_costs():
        return {"can_costs": False}
    labor: dict[str, dict] = {}
    for t in wo.time_entries:
        row = labor.setdefault(t.user_id, {"name": t.user.display_name if t.user else "",
                                           "minutes": 0, "cost": 0.0, "unrated": False})
        row["minutes"] += t.minutes
        row["cost"] += t.labor_cost or 0.0
        row["unrated"] = row["unrated"] or not t.hourly_rate
    lines = list(db().scalars(select(WorkOrderCost).where(WorkOrderCost.work_order_id == wo.id)
                              .order_by(WorkOrderCost.cost_date, WorkOrderCost.created_at)))
    labor_total = sum(r["cost"] for r in labor.values())
    vendor_total = sum(c.amount for c in lines if c.kind == "Vendor")
    misc_total = sum(c.amount for c in lines if c.kind == "Misc")
    parts = list(db().scalars(select(WorkOrderPart).where(WorkOrderPart.work_order_id == wo.id)
                              .order_by(WorkOrderPart.created_at)))
    parts_total = sum(p.total for p in parts)
    return {
        "parts": parts,
        "parts_total": parts_total,
        "can_costs": True,
        "labor_rows": sorted(labor.values(), key=lambda r: r["name"]),
        "cost_lines": lines,
        "labor_total": labor_total,
        "vendor_total": vendor_total,
        "misc_total": misc_total,
        "cost_total": labor_total + vendor_total + misc_total + parts_total,
        "cost_vendors": list(db().scalars(select(Vendor).where(Vendor.active.is_(True))
                                          .order_by(Vendor.company_name))),
    }


@bp.post("/work-orders/<wo_id>/costs")
def add_work_order_cost(wo_id):
    require_manager()
    wo = db().get(WorkOrder, wo_id)
    if wo is None or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    f = request.form
    try:
        services.add_work_order_cost(
            db(), wo, me(), f.get("kind", ""), f.get("amount"), f.get("description"),
            parse_date(f.get("cost_date")) or dt.date.today(), vendor_id=field(f, "vendor_id"),
            invoice_number=field(f, "invoice_number"), notes=field(f, "notes"),
            charge_to=field(f, "charge_to"), chargeable=_is_checked(f, "chargeable"))
        db().commit()
        flash("Cost added.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.work_order_detail", wo_id=wo.id) + ("#tab-vendor" if f.get("kind") == "Vendor" else "#tab-misc"))


@bp.get("/tenant-charges")
def tenant_charges():
    """Costs charged to a tenant or lease, with billing status and totals by status."""
    require_manager()
    pid = selected_property_id()
    choice = costs.period_from_args(request.args)
    wo_ids = [w.id for w in costs.scope_work_orders(db(), me(), property_id=pid)]
    status = request.args.get("status") or ""
    rows = []
    if wo_ids:
        q = (select(WorkOrderCost).where(
                WorkOrderCost.work_order_id.in_(wo_ids), WorkOrderCost.charge_status.is_not(None),
                WorkOrderCost.cost_date >= choice.start, WorkOrderCost.cost_date <= choice.end)
             .order_by(WorkOrderCost.cost_date.desc()))
        if status in CHARGE_STATUSES:
            q = q.where(WorkOrderCost.charge_status == status)
        q = listing.apply_sort("tenant_charges", q, request.args, [WorkOrderCost.cost_date.desc()])
        rows = list(db().scalars(q))
    shown = listing.shown_columns(db(), me(), "tenant_charges")
    totals = {s: 0.0 for s in CHARGE_STATUSES}
    for c in rows:
        totals[c.charge_status] = totals.get(c.charge_status, 0.0) + c.amount
    return render_template("tenant_charges.html", rows=rows, choice=choice, periods=costs.PERIOD_CHOICES,
                           totals=totals, statuses=CHARGE_STATUSES, status=status,
                           properties=visible_properties(), selected=pid, shown=shown,
                           headers=listing.header_cells("tenant_charges", shown, request.args, "main.tenant_charges"),
                           column_choices=listing.choices("tenant_charges"))


@bp.post("/tenant-charges/<cost_id>/status")
def set_tenant_charge_status(cost_id):
    require_manager()
    cost = db().get(WorkOrderCost, cost_id)
    wo = db().get(WorkOrder, cost.work_order_id) if cost else None
    if cost is None or wo is None or not services.can_see_property(me(), wo.property_id):
        abort(404)
    try:
        services.set_charge_status(db(), cost, me(), request.form.get("status", ""))
        db().commit()
        flash("Charge status saved.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.tenant_charges"))


@bp.get("/response-times")
def response_times():
    """Acknowledge, start and close times, and repeat repairs, by priority and by technician."""
    require_manager()
    choice = costs.period_from_args(request.args)
    pid = selected_property_id()
    prop_ids = services.visible_property_ids(me())
    if pid:
        prop_ids = [pid] if prop_ids is None or pid in prop_ids else []
    report = metrics.response_report(db(), prop_ids, choice.start, choice.end)
    return render_template("response_times.html", report=report, choice=choice, periods=costs.PERIOD_CHOICES,
                           properties=visible_properties(), selected=pid)


@bp.post("/work-orders/<wo_id>/costs/<cost_id>/delete")
def delete_work_order_cost(wo_id, cost_id):
    require_manager()
    cost = db().get(WorkOrderCost, cost_id)
    wo = db().get(WorkOrder, wo_id)
    if cost is None or wo is None or cost.work_order_id != wo.id or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    tab = "#tab-vendor" if cost.kind == "Vendor" else "#tab-misc"
    db().delete(cost)
    db().commit()
    flash("Cost removed.", "ok")
    return redirect(url_for("main.work_order_detail", wo_id=wo.id) + tab)


@bp.post("/work-orders/<wo_id>/parts")
def add_work_order_part(wo_id):
    require_manager()
    wo = db().get(WorkOrder, wo_id)
    if wo is None or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    f = request.form
    try:
        services.add_work_order_part(db(), wo, me(), f.get("part_name"), f.get("quantity"),
                                     f.get("unit_cost"), field(f, "notes"),
                                     stock_id=f.get("stock_id") or None)
        db().commit()
        flash("Part added.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.work_order_detail", wo_id=wo.id) + "#tab-parts")


@bp.post("/work-orders/<wo_id>/parts/<part_id>/delete")
def delete_work_order_part(wo_id, part_id):
    require_manager()
    part = db().get(WorkOrderPart, part_id)
    wo = db().get(WorkOrder, wo_id)
    if part is None or wo is None or part.work_order_id != wo.id or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    services.remove_work_order_part(db(), wo, part, me())
    db().commit()
    flash("Part removed.", "ok")
    return redirect(url_for("main.work_order_detail", wo_id=wo.id) + "#tab-parts")


@bp.post("/work-orders/<wo_id>/time")
def add_time_entry(wo_id):
    """A time entry typed in as decimal hours: 1 is an hour, 0.25 is 15 minutes."""
    wo = db().get(WorkOrder, wo_id)
    if wo is None or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    try:
        minutes = services.hours_to_minutes(request.form.get("hours"))
        services.add_time_entry(db(), wo, me(), parse_date(request.form.get("work_date")) or dt.date.today(),
                                minutes, field(request.form, "notes"))
        db().commit()
        flash("Time recorded.", "ok")
    except ValueError as exc:
        _fail(str(exc) or "Enter a valid time.")
    return redirect(url_for("main.work_order_detail", wo_id=wo.id) + "#tab-time")


@bp.post("/work-orders/<wo_id>/time/<entry_id>/edit")
def edit_time_entry(wo_id, entry_id):
    wo = db().get(WorkOrder, wo_id)
    entry = db().get(TimeEntry, entry_id)
    if wo is None or entry is None or entry.work_order_id != wo.id or not services.can_view_work_order(db(), me(), wo):
        abort(404)
    try:
        minutes = services.hours_to_minutes(request.form.get("hours"))
        services.update_time_entry(db(), entry, me(), parse_date(request.form.get("work_date")) or dt.date.today(),
                                   minutes, field(request.form, "notes"))
        db().commit()
        flash("Time updated.", "ok")
    except ValueError as exc:
        db().rollback()
        _fail(str(exc) or "Enter a valid time.")
    return redirect(url_for("main.work_order_detail", wo_id=wo.id) + "#tab-time")


@bp.post("/work-orders/<wo_id>/time/<entry_id>/delete")
def delete_time_entry(wo_id, entry_id):
    wo = db().get(WorkOrder, wo_id)
    entry = db().get(TimeEntry, entry_id)
    if wo is None or entry is None or entry.work_order_id != wo.id or not services.can_view_work_order(db(), me(), wo):
        abort(404)
    try:
        services.delete_time_entry(db(), entry, me())
        db().commit()
        flash("Time entry deleted. It stays in the audit log.", "ok")
    except ValueError as exc:
        db().rollback()
        _fail(str(exc))
    return redirect(url_for("main.work_order_detail", wo_id=wo.id) + "#tab-time")


@bp.post("/work-orders/<wo_id>/timer/start")
def start_timer(wo_id):
    wo = db().get(WorkOrder, wo_id)
    if wo is None or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    try:
        services.start_timer(db(), wo, me())
        db().commit()
        flash("Timer started. Press End when you stop.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.work_order_detail", wo_id=wo.id) + "#tab-time")


@bp.post("/work-orders/<wo_id>/timer/stop")
def stop_timer(wo_id):
    wo = db().get(WorkOrder, wo_id)
    if wo is None or not services.can_edit_work_order(db(), me(), wo):
        abort(404)
    try:
        entry = services.stop_timer(db(), wo, me())
        db().commit()
        flash(f"Time recorded: {entry.minutes} minutes ({entry.hours:.2f} h).", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.work_order_detail", wo_id=wo.id) + "#tab-time")


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------

@bp.post("/documents/<parent_type>/<parent_id>")
def upload_document(parent_type, parent_id):
    if not check_parent(parent_type, parent_id, write=True):
        abort(404)
    # The file picker and the phone camera button both post; use whichever has a file.
    upload = next((f for f in (request.files.get("file"), request.files.get("camera"))
                   if f is not None and f.filename), None)
    if upload is None:
        flash("Choose a photo or document to upload.", "error")
        return redirect(_parent_url(parent_type, parent_id))
    extension = upload.filename.rsplit(".", 1)[-1].lower() if "." in upload.filename else ""
    if extension not in ALLOWED_EXTENSIONS:
        flash("That file type isn't allowed. Use a photo (PNG, JPG, GIF, WEBP) or a document (PDF, Word, Excel, CSV, TXT).", "error")
        return redirect(_parent_url(parent_type, parent_id))
    stored = uuid.uuid4().hex
    upload.save(os.path.join(current_app.config["UPLOAD_FOLDER"], stored))
    db().add(Document(
        parent_type=parent_type, parent_id=parent_id,
        file_name=secure_filename(upload.filename) or f"file.{extension}",
        stored_name=stored,
        content_type=upload.mimetype or mimetypes.guess_type(upload.filename)[0] or "application/octet-stream",
        category_id=field(request.form, "category_id"),
        expires_on=parse_date(request.form.get("expires_on")),
        uploaded_by_id=me().id,
    ))
    db().commit()
    flash("Photo added." if extension in IMAGE_EXTENSIONS else "Document added.", "ok")
    return redirect(_parent_url(parent_type, parent_id))


@bp.get("/documents/<doc_id>")
def download_document(doc_id):
    doc = db().get(Document, doc_id)
    if doc is None or not check_parent(doc.parent_type, doc.parent_id, write=False):
        abort(404)
    # ?inline=1 shows photos in the page; otherwise the file downloads.
    inline = request.args.get("inline") == "1" and is_image(doc)
    return send_from_directory(current_app.config["UPLOAD_FOLDER"], doc.stored_name,
                               download_name=doc.file_name, mimetype=doc.content_type,
                               as_attachment=not inline)


@bp.post("/documents/<doc_id>/delete")
def delete_document(doc_id):
    """Removes the link and the stored file. Only the uploader's manager or an administrator may do this."""
    doc = db().get(Document, doc_id)
    if doc is None or not check_parent(doc.parent_type, doc.parent_id, write=True):
        abort(404)
    require_manager()
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], doc.stored_name)
    parent_url = _parent_url(doc.parent_type, doc.parent_id)
    db().delete(doc)
    db().commit()
    if os.path.exists(path):
        os.remove(path)
    flash("Removed.", "ok")
    return redirect(parent_url)


_PARENT_ENDPOINTS = {
    "property": ("main.property_detail", "property_id"),
    "building": ("main.building_detail", "building_id"),
    "floor": ("main.floor_detail", "floor_id"),
    "unit": ("main.unit_detail", "unit_id"),
    "location": ("main.room_detail", "room_id"),
    "asset": ("main.asset_detail", "asset_id"),
    "work_order": ("main.work_order_detail", "wo_id"),
    "vendor": ("main.vendor_detail", "vendor_id"),
    "pm_schedule": ("main.pm_schedule_detail", "schedule_id"),
    "user": ("main.user_detail", "user_id"),
}


def _parent_url(parent_type, parent_id):
    endpoint, arg = _PARENT_ENDPOINTS[parent_type]
    return url_for(endpoint, **{arg: parent_id}) + "#tab-documents"


# ---------------------------------------------------------------------------
# Units and assets
# ---------------------------------------------------------------------------

@bp.get("/units")
def units():
    pid = selected_property_id()
    q = select(Unit).where(Unit.active.is_(True)).order_by(Unit.sort_key, Unit.unit_number)
    prop_ids = [pid] if pid else services.visible_property_ids(me())
    if prop_ids is not None:
        q = q.where(Unit.property_id.in_(prop_ids))
    q = listing.apply_sort("units", q, request.args, [Unit.sort_key, Unit.unit_number])
    page = paginate_query(q)
    shown = listing.shown_columns(db(), me(), "units")
    open_counts = {}
    for wo in db().scalars(services.visible_work_orders(me()).where(
            WorkOrder.status.in_(OPEN_STATUSES), WorkOrder.unit_id.is_not(None))):
        open_counts[wo.unit_id] = open_counts.get(wo.unit_id, 0) + 1
    return render_template("units.html", page=page, units=page.items, open_counts=open_counts,
                           occupancy=OCCUPANCY_STATUSES, selected=pid, properties=visible_properties(),
                           shown=shown, headers=listing.header_cells("units", shown, request.args, "main.units"),
                           column_choices=listing.choices("units"))


@bp.get("/units/<unit_id>")
def unit_detail(unit_id):
    unit = db().get(Unit, unit_id)
    if unit is None or not services.can_see_property(me(), unit.property_id):
        abort(404)
    assets = [a for a in visible_assets() if a.unit_id == unit.id]
    rooms = list(db().scalars(select(Location).where(Location.unit_id == unit.id).order_by(Location.name)))
    choice = costs.period_from_args(request.args)
    report = costs.cost_report(db(), costs.scope_work_orders(db(), me(), level="unit", record_id=unit.id),
                               choice) if can_see_costs() else None
    return render_template(
        "unit_detail.html", unit=unit, assets=assets, rooms=rooms,
        choice=choice, report=report, can_costs=can_see_costs(),
        orders=visible_work_orders_for(WorkOrder.unit_id, unit.id),
        occupancy=OCCUPANCY_STATUSES, documents=documents_for("unit", unit.id),
        path=services.location_path(db(), unit),
        floors=list(db().scalars(select(Floor).where(
            Floor.building_id == unit.building_id,
            or_(Floor.active.is_(True), Floor.id == unit.floor_id)).order_by(Floor.level, Floor.name))),
    )


@bp.post("/units/<unit_id>/occupancy")
def set_occupancy(unit_id):
    require_manager()
    unit = db().get(Unit, unit_id)
    if unit is None or not services.can_see_property(me(), unit.property_id):
        abort(404)
    try:
        services.change_occupancy(db(), unit, request.form.get("occupancy_status", ""), me())
        db().commit()
        flash(f"Unit {unit.unit_number} set to {unit.occupancy_status}.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.unit_detail", unit_id=unit.id))


def _asset_fields(form):
    return {
        "name": (form.get("name") or "").strip(),
        "asset_type_id": field(form, "asset_type_id"),
        "make": field(form, "make"),
        "model": field(form, "model"),
        "serial_number": field(form, "serial_number"),
        "install_date": parse_date(form.get("install_date")),
        "warranty_expires": parse_date(form.get("warranty_expires")),
        "expected_life_years": int(form["expected_life_years"]) if (form.get("expected_life_years") or "").strip() else None,
        "certificate_expires": parse_date(form.get("certificate_expires")),
        "inspection_due": parse_date(form.get("inspection_due")),
        "parent_asset_id": field(form, "parent_asset_id"),
    }


def _clear_search_url():
    """This list's address without its search text (and without the page number)."""
    args = {k: v for k, v in request.args.items() if k not in ("q", "page")}
    return url_for(request.endpoint, **(request.view_args or {}), **args)


@bp.get("/assets")
def assets():
    pid = selected_property_id()
    show_inactive = request.args.get("inactive") == "1"
    q = select(Asset).where(Asset.active.is_(not show_inactive))
    prop_ids = [pid] if pid else services.visible_property_ids(me())
    if prop_ids is not None:
        q = q.where(Asset.property_id.in_(prop_ids))
    search = (request.args.get("q") or "").strip()
    if search:
        like = f"%{search}%"
        q = q.where(or_(
            Asset.name.ilike(like), Asset.make.ilike(like), Asset.model.ilike(like),
            Asset.serial_number.ilike(like),
            Asset.asset_type_id.in_(select(LookupValue.id).where(LookupValue.value.ilike(like))),
        ))
    q = listing.apply_sort("assets", q, request.args, [Asset.name])
    page = paginate_query(q)
    shown = listing.shown_columns(db(), me(), "assets")
    return render_template("assets.html", page=page, assets=page.items, selected=pid, show_inactive=show_inactive,
                           search=search, clear_url=_clear_search_url(),
                           properties=visible_properties(), lookups=all_lookups(),
                           scopes=services.scope_choices(db(), me()), all_assets=visible_assets(),
                           shown=shown, headers=listing.header_cells("assets", shown, request.args, "main.assets"),
                           column_choices=listing.choices("assets"))


@bp.post("/assets")
def create_asset():
    require_manager()
    f = request.form
    try:
        data = _asset_fields(f)
        if not data["name"] or not data["asset_type_id"]:
            raise ValueError("Name and asset type are required.")
        scope = services.scope_from_choice(db(), f.get("where", ""))
        if not services.can_see_property(me(), scope["property_id"]):
            raise ValueError("You don't have access to that property.")
        asset = Asset(active=True, **scope, **data)
        db().add(asset)
        db().commit()
        flash("Asset added.", "ok")
        return redirect(url_for("main.asset_detail", asset_id=asset.id))
    except ValueError as exc:
        _fail(str(exc))
        return redirect(url_for("main.assets"))


@bp.get("/assets/<asset_id>")
def asset_detail(asset_id):
    asset = db().get(Asset, asset_id)
    if asset is None or not services.can_see_property(me(), asset.property_id):
        abort(404)
    orders = [wo for wo in db().scalars(select(WorkOrder).where(WorkOrder.assets.any(Asset.id == asset.id))
                                        .order_by(WorkOrder.created_at.desc()))
              if services.can_view_work_order(db(), me(), wo)]
    schedules = list(db().scalars(select(PMSchedule).where(PMSchedule.assets.any(Asset.id == asset.id))))
    choice = costs.period_from_args(request.args)
    report = costs.cost_report(db(), costs.scope_work_orders(db(), me(), level="asset", record_id=asset.id),
                               choice) if can_see_costs() else None
    return render_template("asset_detail.html", asset=asset, orders=orders, schedules=schedules,
                           choice=choice, report=report, can_costs=can_see_costs(),
                           lookups=all_lookups(), documents=documents_for("asset", asset.id),
                           all_assets=visible_assets(), can_edit=me().role != "Viewer",
                           path=services.location_path(db(), asset),
                           scopes=services.scope_choices(db(), me()), current_scope=services.choice_for(asset))


@bp.post("/assets/<asset_id>")
def update_asset(asset_id):
    require_manager()
    asset = db().get(Asset, asset_id)
    if asset is None or not services.can_see_property(me(), asset.property_id):
        abort(404)
    try:
        for key, value in _asset_fields(request.form).items():
            if key == "name" and not value:
                raise ValueError("Name is required.")
            setattr(asset, key, value)
        if request.form.get("where"):
            scope = services.scope_from_choice(db(), request.form["where"])
            for key, value in scope.items():
                setattr(asset, key, value)
        asset.active = request.form.get("active") == "on"
        db().commit()
        flash("Asset updated.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.asset_detail", asset_id=asset.id))


# ---------------------------------------------------------------------------
# Editing and deleting places and records
# ---------------------------------------------------------------------------

_DELETE_MODELS = {"property": Property, "building": Building, "floor": Floor, "unit": Unit,
                  "location": Location, "asset": Asset, "pm_schedule": PMSchedule,
                  "vendor": Vendor, "request": ServiceRequest, "user": User}
_DELETE_AFTER = {"property": "main.hierarchy", "building": "main.hierarchy", "floor": "main.hierarchy",
                 "unit": "main.hierarchy", "location": "main.hierarchy", "asset": "main.assets",
                 "pm_schedule": "main.pm_schedules", "vendor": "main.vendors",
                 "request": "main.requests_queue", "user": "main.users"}
# Attached photos and documents are linked by parent type, so they are removed with the record.
_DOCUMENT_PARENT = {"property": "property", "building": "building", "floor": "floor", "unit": "unit",
                    "location": "location", "asset": "asset", "pm_schedule": "pm_schedule",
                    "vendor": "vendor"}


def _visible_record(model, record_id):
    """Loads a record the signed-in person may see, or stops with 404."""
    record = db().get(model, record_id)
    if record is None:
        abort(404)
    if model is User:
        if me().role != "Administrator":
            abort(404)
        return record
    prop_id = record.id if model is Property else getattr(record, "property_id", None)
    if not services.can_see_property(me(), prop_id):
        abort(404)
    return record


def _required(form, name: str, label: str) -> str:
    value = (form.get(name) or "").strip()
    if not value:
        raise ValueError(f"{label} is required.")
    return value


def _optional_int(form, name: str, label: str):
    text = (form.get(name) or "").strip()
    if not text:
        return None
    if not text.lstrip("-").isdigit():
        raise ValueError(f"{label} must be a whole number.")
    return int(text)


def _is_checked(form, name: str) -> bool:
    return form.get(name) == "on"


@bp.post("/properties/<property_id>/edit")
def update_property(property_id):
    require_admin()
    prop = _visible_record(Property, property_id)
    pid, f = prop.id, request.form
    try:
        prop.name = _required(f, "name", "Property name")
        prop.address = _required(f, "address", "Address")
        prop.code = services.property_code_for(db(), f.get("code") or prop.code, prop.name, exclude_id=prop.id)
        prop.active = _is_checked(f, "active")
        db().commit()
        flash("Property saved.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.property_detail", property_id=pid))


@bp.post("/buildings/<building_id>/edit")
def update_building(building_id):
    require_manager()
    building = _visible_record(Building, building_id)
    bid, f = building.id, request.form
    try:
        building.name = _required(f, "name", "Building name")
        building.year_built = _optional_int(f, "year_built", "Year built")
        building.active = _is_checked(f, "active")
        db().commit()
        flash("Building saved.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    except IntegrityError:
        _fail("A building with that name already exists in this property. Nothing was changed.")
    return redirect(url_for("main.building_detail", building_id=bid))


@bp.post("/floors/<floor_id>/edit")
def update_floor(floor_id):
    require_manager()
    floor = _visible_record(Floor, floor_id)
    fid, f = floor.id, request.form
    try:
        floor.name = _required(f, "name", "Floor name")
        floor.level = _optional_int(f, "level", "Level")
        floor.active = _is_checked(f, "active")
        db().commit()
        flash("Floor saved.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    except IntegrityError:
        _fail("A floor with that name already exists in this building. Nothing was changed.")
    return redirect(url_for("main.floor_detail", floor_id=fid))


@bp.post("/units/<unit_id>/edit")
def update_unit(unit_id):
    require_manager()
    unit = _visible_record(Unit, unit_id)
    uid, f = unit.id, request.form
    number = (f.get("unit_number") or "").strip()
    try:
        unit.unit_number = _required(f, "unit_number", "Unit number")
        unit.active = _is_checked(f, "active")
        floor_id = (f.get("floor_id") or "").strip()
        if floor_id and floor_id != unit.floor_id:
            floor = db().get(Floor, floor_id)
            if floor is None or floor.property_id != unit.property_id or not services.can_see_property(
                    me(), floor.property_id):
                raise ValueError("Choose a floor in this property.")
            services.move_unit(db(), unit, floor)
        db().commit()
        flash(f"Unit {unit.unit_number} saved.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    except IntegrityError:
        _fail(f"Unit {number} already exists in this property. Nothing was changed.")
    return redirect(url_for("main.unit_detail", unit_id=uid))


@bp.post("/rooms/<room_id>/edit")
def update_room(room_id):
    require_manager()
    room = _visible_record(Location, room_id)
    rid, f = room.id, request.form
    try:
        room.name = _required(f, "name", "Room name")
        room.location_type = (f.get("location_type") or "").strip() or "Room"
        room.active = _is_checked(f, "active")
        where = (f.get("where") or "").strip()
        if where:
            if where.split(":", 1)[0] not in ("floor", "unit"):
                raise ValueError("Rooms go on a floor or inside a unit.")
            scope = services.scope_from_choice(db(), where)
            if not services.can_see_property(me(), scope["property_id"]):
                raise ValueError("You don't have access to that property.")
            services.move_room(db(), room, scope)
        db().commit()
        flash("Room saved.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.room_detail", room_id=rid))


@bp.post("/records/<kind>/<record_id>/delete")
def delete_record(kind, record_id):
    """Deletes a record if nothing refers to it; otherwise deactivates it and says so.
    Work orders are cancelled, not deleted. Users are deactivated, never deleted."""
    model = _DELETE_MODELS.get(kind)
    if model is None:
        abort(404)
    require_admin() if kind in ("property", "user") else require_manager()
    record = _visible_record(model, record_id)
    back = url_for(_DELETE_AFTER[kind])
    if kind == "user":
        if record.id == me().id:
            _fail("You can't deactivate the account you are working as. Switch to another user first.")
            return redirect(back)
        record.active = False
        db().commit()
        flash(f"{services.record_label(record)} was deactivated. Their history is kept.", "ok")
        return redirect(back)

    outcome, message, _files = services.remove_record(db(), record, _DOCUMENT_PARENT.get(kind))
    if outcome == "refused":
        _fail(message)
        return redirect(back)
    db().commit()
    flash(message, "ok" if outcome == "deleted" else "warn")
    return redirect(back)


@bp.get("/audit-log")
def audit_log():
    """Field-level history: who changed what, when, and the old and new value. Administrators only."""
    require_admin()
    table = request.args.get("table", "")
    person = request.args.get("person", "")
    record = request.args.get("record", "")
    q = select(ChangeHistory).order_by(ChangeHistory.changed_at.desc(), ChangeHistory.id)
    if table:
        q = q.where(ChangeHistory.table_name == table)
    if person:
        q = q.where(ChangeHistory.changed_by_id == person)
    if record:
        q = q.where(ChangeHistory.record_id == record)
    q = listing.apply_sort("audit_log", q, request.args, [ChangeHistory.changed_at.desc()])
    page = paginate_query(q, "page")
    names = {u.id: u.display_name for u in db().scalars(select(User))}
    shown = listing.shown_columns(db(), me(), "audit_log")
    archived = {a.record_id: a.id for a in db().scalars(select(ArchivedRecord).where(
        ArchivedRecord.record_id.in_([r.record_id for r in page.items] or [""])))}
    lines = []
    for row in page.items:
        base = {"when": row.changed_at, "who": names.get(row.changed_by_id, "System"),
                "table": row.table_name, "record": row.record_label or row.record_id[:8],
                "record_id": row.record_id}
        if row.action == "update":
            for field, (old, new) in json.loads(row.changed_fields).items():
                lines.append({**base, "field": field, "old": _shown(old), "new": _shown(new)})
        elif row.action == "delete":
            lines.append({**base, "field": "(record)", "old": "exists", "new": "deleted",
                          "archive_id": archived.get(row.record_id)})
        else:
            lines.append({**base, "field": "(record)", "old": "", "new": "created", "archive_id": None})
    tables = sorted(set(db().scalars(select(ChangeHistory.table_name).distinct())))
    return render_template("audit_log.html", page=page, lines=lines, tables=tables,
                           users=sorted(names.items(), key=lambda kv: kv[1]),
                           table=table, person=person, record=record, shown=shown,
                           headers=listing.header_cells("audit_log", shown, request.args, "main.audit_log"),
                           column_choices=listing.choices("audit_log"))


def _shown(value) -> str:
    return "—" if value is None or value == "" else str(value)


@bp.get("/archive")
def archive():
    """Deleted records, kept for reference. Administrators only."""
    require_admin()
    q = listing.apply_sort("archive", select(ArchivedRecord), request.args, [ArchivedRecord.archived_at.desc()])
    page = paginate_query(q, "page")
    names = {u.id: u.display_name for u in db().scalars(select(User))}
    shown = listing.shown_columns(db(), me(), "archive")
    return render_template("archive.html", page=page, names=names, shown=shown,
                           headers=listing.header_cells("archive", shown, request.args, "main.archive"),
                           column_choices=listing.choices("archive"))


@bp.get("/archive/<archive_id>")
def archive_detail(archive_id):
    require_admin()
    row = db().get(ArchivedRecord, archive_id)
    if row is None:
        abort(404)
    snapshot = json.loads(row.snapshot)
    return render_template("archive_detail.html", row=row, fields=snapshot.get("fields", {}),
                           documents=snapshot.get("documents", []),
                           who=db().get(User, row.archived_by_id).display_name if row.archived_by_id else "System")


@bp.post("/buildings/<building_id>/apply-layout")
def apply_layout(building_id):
    """Rebuilds the Ranstead floors, units, and Floor 1 rooms. Administrators only."""
    require_admin()
    building = _visible_record(Building, building_id)
    try:
        message = services.apply_building_layout(db(), building)
        db().commit()
        flash(message, "ok")
    except ValueError as exc:
        _fail(str(exc))
    except IntegrityError:
        _fail("The new unit numbers clash with existing units. Nothing was changed.")
    return redirect(url_for("main.hierarchy"))


# ---------------------------------------------------------------------------
# Preventive maintenance and checklists
# ---------------------------------------------------------------------------

def _season_from_form(f) -> tuple[str, str | None]:
    """Returns (season, custom_months) from the form, validated."""
    season = f.get("season") or "Year-round"
    if season not in SEASON_CHOICES:
        raise ValueError("Pick a season from the list.")
    if season != "Custom":
        return season, None
    months = sorted({int(m) for m in f.getlist("months") if m.isdigit() and 1 <= int(m) <= 12})
    if not months:
        raise ValueError("For a custom schedule, tick at least one month.")
    return season, ",".join(str(m) for m in months)


def _interval_from_form(f) -> tuple[int, str]:
    interval_count = int(f.get("interval_count") or 0)
    interval_unit = f.get("interval_unit") or "months"
    if interval_unit not in INTERVAL_UNITS or interval_count < 1:
        raise ValueError("Enter an interval of at least 1 day, week, or month.")
    return interval_count, interval_unit


@bp.get("/pm")
def pm_schedules():
    require_manager()
    pid = selected_property_id()
    q = select(PMSchedule)
    prop_ids = [pid] if pid else services.visible_property_ids(me())
    if prop_ids is not None:
        q = q.where(PMSchedule.property_id.in_(prop_ids))
    search = (request.args.get("q") or "").strip()
    if search:
        like = f"%{search}%"
        q = q.where(or_(
            PMSchedule.name.ilike(like),
            PMSchedule.description.ilike(like),
            PMSchedule.location_id.in_(select(Location.id).where(Location.name.ilike(like))),
            PMSchedule.unit_id.in_(select(Unit.id).where(Unit.unit_number.ilike(like))),
            PMSchedule.assets.any(Asset.name.ilike(like)),
        ))
    clear_url = url_for("main.pm_schedules", **{k: v for k, v in request.args.items() if k not in ("q", "page")})
    q = listing.apply_sort("pm_schedules", q, request.args,
                           [PMSchedule.active.desc(), PMSchedule.next_due_date, PMSchedule.name])
    page = paginate_query(q)
    shown = listing.shown_columns(db(), me(), "pm_schedules")
    templates = list(db().scalars(select(ChecklistTemplate).where(ChecklistTemplate.active.is_(True))))
    return render_template(
        "pm.html", page=page, schedules=page.items, templates=templates, selected=pid,
        search=search, clear_url=clear_url,
        properties=visible_properties(), lookups=all_lookups(), priorities=PRIORITIES,
        intervals=INTERVAL_UNITS, scopes=services.scope_choices(db(), me()),
        assets=visible_assets(), seasons=SEASON_CHOICES,
        workgroups=list(db().scalars(select(Workgroup).where(Workgroup.active.is_(True)))),
        shown=shown, headers=listing.header_cells("pm_schedules", shown, request.args, "main.pm_schedules"),
        column_choices=listing.choices("pm_schedules"),
    )


def _save_loop(rows, load, plan, apply, label):
    """Runs one change per row. A row that fails is rolled back and reported; the others still save."""
    done, problems = 0, []
    for rid in rows:
        record = load(rid)
        if record is None:
            continue
        try:
            changes = plan(record, rid)
            if not changes:
                continue
            apply(record, changes)
            db().commit()
            done += 1
        except ValueError as exc:
            db().rollback()
            problems.append(f"{label(record)}: {exc}")
    return done, problems


def _set_fields(record, changes):
    """Sets plain fields on a record, recording the person who made the change for the audit log."""
    db().info["actor_id"] = me().id
    for name, value in changes.items():
        setattr(record, name, value)
    db().flush()


def _save_units(f, rows, selected):
    bulk = f.get("bulk_occupancy", "")

    def load(rid):
        unit = db().get(Unit, rid)
        return unit if unit and services.can_see_property(me(), unit.property_id) else None

    def plan(unit, rid):
        new = bulk if (rid in selected and bulk) else f.get(f"inline_occupancy_{rid}")
        return {"occupancy": new} if new and new != unit.occupancy_status else {}

    def apply(unit, changes):
        services.change_occupancy(db(), unit, changes["occupancy"], me())

    return _save_loop(rows, load, plan, apply, lambda u: f"Unit {u.unit_number}")


def _save_assets(f, rows, selected):
    bulk = f.get("bulk_inspection", "").strip()

    def load(rid):
        asset = db().get(Asset, rid)
        return asset if asset and services.can_see_property(me(), asset.property_id) else None

    def plan(asset, rid):
        changes = {}
        raw_warranty = f.get(f"inline_warranty_{rid}")
        if raw_warranty is not None and parse_date(raw_warranty) != asset.warranty_expires:
            changes["warranty_expires"] = parse_date(raw_warranty)
        raw_inspection = bulk if (rid in selected and bulk) else f.get(f"inline_inspection_{rid}")
        if raw_inspection is not None and parse_date(raw_inspection) != asset.inspection_due:
            changes["inspection_due"] = parse_date(raw_inspection)
        return changes

    return _save_loop(rows, load, plan, _set_fields, lambda a: a.name)


def _save_vendors(f, rows, selected):
    bulk = f.get("bulk_status", "")

    def load(rid):
        return db().get(Vendor, rid)

    def plan(vendor, rid):
        changes = {}
        status = bulk if (rid in selected and bulk) else f.get(f"inline_status_{rid}")
        if status and status != vendor.status:
            if status not in VENDOR_STATUSES:
                raise ValueError("Unknown status.")
            changes["status"] = status
        for name in ("license_expires", "insurance_expires"):
            raw = f.get(f"inline_{name}_{rid}")
            if raw is not None and parse_date(raw) != getattr(vendor, name):
                changes[name] = parse_date(raw)
        return changes

    return _save_loop(rows, load, plan, _set_fields, lambda v: v.company_name)


def _save_inventory(f, rows, selected):
    bulk = f.get("bulk_minimum", "").strip()

    def load(rid):
        item = db().get(InventoryItem, rid)
        return item if item and _can_manage(item.property_id) else None

    def plan(item, rid):
        raw = bulk if (rid in selected and bulk) else f.get(f"inline_minimum_{rid}")
        if raw is None:
            return {}
        raw = raw.strip()
        new = None  # blank clears the minimum
        if raw:
            try:
                new = float(raw)
            except ValueError:
                raise ValueError("Enter the minimum as a number.") from None
            if new < 0:
                raise ValueError("The minimum cannot be negative.")
        return {} if new == item.minimum_quantity else {"minimum_quantity": new}

    return _save_loop(rows, load, plan, _set_fields, lambda i: i.name)


def _save_tenant_charges(f, rows, selected):
    bulk = f.get("bulk_status", "")

    def load(rid):
        cost = db().get(WorkOrderCost, rid)
        wo = db().get(WorkOrder, cost.work_order_id) if cost else None
        return cost if wo and cost.charge_status and services.can_see_property(me(), wo.property_id) else None

    def plan(cost, rid):
        status = bulk if (rid in selected and bulk) else f.get(f"inline_status_{rid}")
        return {"charge_status": status} if status and status != cost.charge_status else {}

    def apply(cost, changes):
        services.set_charge_status(db(), cost, me(), changes["charge_status"])

    return _save_loop(rows, load, plan, apply, lambda c: c.description)


LIST_SAVERS = {
    "units": _save_units,
    "assets": _save_assets,
    "vendors": _save_vendors,
    "inventory": _save_inventory,
    "tenant_charges": _save_tenant_charges,
}


@bp.post("/lists/<list_key>/save")
def save_list(list_key):
    """Saves inline cell edits on every row of a list screen, then applies the bulk fields to the ticked rows."""
    if list_key not in LIST_SAVERS:
        abort(404)
    if list_key != "inventory":  # inventory checks manager rights per property, row by row
        require_manager()
    f = request.form
    done, problems = LIST_SAVERS[list_key](f, f.getlist("rows"), set(f.getlist("ids")))
    if done:
        flash(f"Saved changes to {done} row{'s' if done != 1 else ''}.", "ok")
    for problem in problems[:8]:
        flash(problem, "error")
    if len(problems) > 8:
        flash(f"{len(problems) - 8} more could not be changed.", "error")
    return redirect(_safe_next(f.get("next")) or url_for(listing.LISTS[list_key]["endpoint"]))


def _whole_number(value):
    try:
        return int(str(value).strip())
    except ValueError:
        raise ValueError("Enter the interval as a whole number.") from None


def _date_value(value):
    try:
        return dt.date.fromisoformat(str(value).strip())
    except ValueError:
        raise ValueError("Enter the next run date as a date.") from None


@bp.post("/pm/bulk")
def bulk_pm_schedules():
    """Saves inline edits on every row, then applies the bulk fields to the ticked rows."""
    require_manager()
    f = request.form
    selected = set(f.getlist("ids"))
    b_count = f.get("bulk_count", "").strip()
    b_unit = f.get("bulk_unit", "")
    b_priority = f.get("bulk_priority", "")
    b_active = f.get("bulk_active", "")
    b_due = (f.get("bulk_due") or "").strip()
    done, problems = 0, []
    for sid in f.getlist("rows"):
        s = db().get(PMSchedule, sid)
        if s is None or not services.can_see_property(me(), s.property_id):
            continue
        changes: dict = {}
        try:
            if f.get(f"inline_count_{sid}") is not None or f.get(f"inline_unit_{sid}") is not None:
                count = _whole_number(f.get(f"inline_count_{sid}") or s.interval_count)
                unit = f.get(f"inline_unit_{sid}") or s.interval_unit
                if (count, unit) != (s.interval_count, s.interval_unit):
                    changes.update(interval_count=count, interval_unit=unit)
            if f.get(f"inline_priority_{sid}") not in (None, s.priority):
                changes["priority"] = f.get(f"inline_priority_{sid}")
            if f.get(f"inline_active_{sid}") is not None and (f.get(f"inline_active_{sid}") == "1") != s.active:
                changes["active"] = f.get(f"inline_active_{sid}") == "1"
            raw_due = (f.get(f"inline_due_{sid}") or "").strip()
            if raw_due and raw_due != s.next_due_date.isoformat():
                changes["next_due_date"] = _date_value(raw_due)
            if sid in selected:
                if b_count or b_unit:
                    changes["interval_count"] = _whole_number(b_count) if b_count else changes.get("interval_count", s.interval_count)
                    changes["interval_unit"] = b_unit or changes.get("interval_unit", s.interval_unit)
                if b_priority:
                    changes["priority"] = b_priority
                if b_active in ("1", "0"):
                    changes["active"] = b_active == "1"
                if b_due:
                    changes["next_due_date"] = _date_value(b_due)
            if not changes:
                continue
            services.update_pm_schedule(db(), s, changes)
            db().commit()
            done += 1
        except ValueError as exc:
            db().rollback()
            problems.append(f"{s.name}: {exc}")
    if done:
        flash(f"Saved changes to {done} PM schedule{'s' if done != 1 else ''}.", "ok")
    for problem in problems[:8]:
        flash(problem, "error")
    return redirect(_safe_next(f.get("next")) or url_for("main.pm_schedules"))


@bp.post("/pm")
def create_pm_schedule():
    require_manager()
    f = request.form
    try:
        name = (f.get("name") or "").strip()
        if not name:
            raise ValueError("Give the schedule a name.")
        scope = services.scope_from_choice(db(), f.get("where", ""))
        if not services.can_see_property(me(), scope["property_id"]):
            raise ValueError("You don't have access to that property.")
        interval_count, interval_unit = _interval_from_form(f)
        season, custom_months = _season_from_form(f)
        assets = services.load_assets(db(), services.asset_ids_from(f), scope["property_id"])
        schedule = PMSchedule(
            name=name, description=field(f, "description"),
            property_id=scope["property_id"], building_id=scope["building_id"],
            floor_id=scope["floor_id"], unit_id=scope["unit_id"], location_id=scope["location_id"],
            asset_id=assets[0].id if assets else None, assets=assets,
            priority=f.get("priority") or "Normal", interval_unit=interval_unit,
            interval_count=interval_count, season=season, custom_months=custom_months,
            next_due_date=parse_date(f.get("next_due_date")) or dt.date.today(),
            default_trade_id=field(f, "default_trade_id"),
            default_workgroup_id=field(f, "default_workgroup_id"),
            checklist_template_id=field(f, "checklist_template_id"),
        )
        db().add(schedule)
        db().commit()
        flash("PM schedule added.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.pm_schedules"))


@bp.post("/pm/<schedule_id>/update")
def update_pm_schedule(schedule_id):
    require_manager()
    s = db().get(PMSchedule, schedule_id)
    if s is None or not services.can_see_property(me(), s.property_id):
        abort(404)
    f = request.form
    try:
        name = (f.get("name") or "").strip()
        if not name:
            raise ValueError("Give the schedule a name.")
        s.interval_count, s.interval_unit = _interval_from_form(f)
        s.season, s.custom_months = _season_from_form(f)
        s.name = name
        s.description = field(f, "description")
        s.priority = f.get("priority") or s.priority
        s.assets = services.load_assets(db(), services.asset_ids_from(f), s.property_id)
        s.asset_id = s.assets[0].id if s.assets else None
        chosen = field(f, "checklist_template_id")
        if chosen:
            template = db().get(ChecklistTemplate, chosen)
            if template is None or template.property_id != s.property_id or not template.active:
                raise ValueError("Choose a checklist that is in use at this property.")
        s.checklist_template_id = chosen
        next_due = parse_date(f.get("next_due_date"))
        if next_due:
            s.next_due_date = next_due
        s.active = f.get("active") == "on"
        db().commit()
        flash("PM schedule saved.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.pm_schedule_detail", schedule_id=schedule_id))


@bp.post("/pm/<schedule_id>/toggle")
def toggle_pm(schedule_id):
    require_manager()
    s = db().get(PMSchedule, schedule_id)
    if s is None or not services.can_see_property(me(), s.property_id):
        abort(404)
    s.active = not s.active
    db().commit()
    flash(f"PM schedule {'enabled' if s.active else 'disabled'}.", "ok")
    return redirect(url_for("main.pm_schedules"))


@bp.post("/pm/run")
def run_pm_now():
    require_manager()
    created = services.generate_due_pm(db(), actor=me())
    db().commit()
    flash(f"Created {len(created)} PM work order(s).", "ok")
    return redirect(url_for("main.pm_schedules"))


def _active_checklists(property_id):
    return list(db().scalars(select(ChecklistTemplate).where(
        ChecklistTemplate.property_id == property_id, ChecklistTemplate.active.is_(True))
        .order_by(ChecklistTemplate.name)))


def _checklist_visible(template_id):
    """A checklist the person can manage (managers of its property), or a 404."""
    template = db().get(ChecklistTemplate, template_id)
    if template is None or not services.can_see_property(me(), template.property_id):
        abort(404)
    return template


def _checklist_item_of(template, item_id):
    item = db().get(ChecklistTemplateItem, item_id)
    if item is None or item.template_id != template.id:
        abort(404)
    return item


@bp.get("/checklists")
def checklists():
    require_manager()
    prop_ids = services.visible_property_ids(me())
    q = select(ChecklistTemplate)
    if prop_ids is not None:
        q = q.where(ChecklistTemplate.property_id.in_(prop_ids))
    search = (request.args.get("q") or "").strip()
    if search:
        like = f"%{search}%"
        q = q.where(or_(
            ChecklistTemplate.name.ilike(like), ChecklistTemplate.description.ilike(like),
            ChecklistTemplate.items.any(ChecklistTemplateItem.description.ilike(like))))
    q = listing.apply_sort("checklists", q, request.args, [ChecklistTemplate.name])
    page = paginate_query(q)
    shown = listing.shown_columns(db(), me(), "checklists")
    props = visible_properties()
    used = dict(db().execute(select(PMSchedule.checklist_template_id, sa_func.count()).where(
        PMSchedule.checklist_template_id.isnot(None)).group_by(PMSchedule.checklist_template_id)).all())
    return render_template(
        "checklists.html", page=page, templates=page.items, shown=shown, used=used,
        headers=listing.header_cells("checklists", shown, request.args, "main.checklists"),
        column_choices=listing.choices("checklists"), search=search, clear_url=_clear_search_url(),
        properties=props, property_names={p.id: p.name for p in props})


@bp.post("/checklists")
def create_checklist():
    require_manager()
    f = request.form
    name = (f.get("name") or "").strip()
    prop = f.get("property_id") or (visible_properties()[0].id if visible_properties() else None)
    if not name or not prop:
        flash("A checklist needs a name and a property.", "error")
        return redirect(url_for("main.checklists"))
    if not services.can_see_property(me(), prop):
        abort(404)
    template = ChecklistTemplate(property_id=prop, name=name, description=field(f, "description"))
    db().add(template)
    db().commit()
    flash("Checklist added. Now add its items.", "ok")
    return redirect(url_for("main.checklist_detail", template_id=template.id))


@bp.get("/checklists/<template_id>")
def checklist_detail(template_id):
    require_manager()
    template = _checklist_visible(template_id)
    used_on = db().scalar(select(sa_func.count()).select_from(PMSchedule).where(
        PMSchedule.checklist_template_id == template.id)) or 0
    prop = db().get(Property, template.property_id)
    return render_template("checklist_detail.html", template=template, used_on=used_on,
                           property_name=prop.name if prop else "")


@bp.post("/checklists/<template_id>")
def update_checklist(template_id):
    """Changes a checklist's name, description and whether it is in use. Items are changed one at a
    time on the checklist's page. Work orders keep the items they were given."""
    require_manager()
    template = _checklist_visible(template_id)
    f = request.form
    name = (f.get("name") or "").strip()
    if not name:
        flash("A checklist needs a name.", "error")
        return redirect(url_for("main.checklist_detail", template_id=template.id))
    template.name = name
    template.description = field(f, "description")
    template.active = f.get("active") == "on"
    db().commit()
    flash("Checklist saved.", "ok")
    return redirect(url_for("main.checklist_detail", template_id=template.id))


@bp.post("/checklists/<template_id>/items")
def add_checklist_item(template_id):
    require_manager()
    template = _checklist_visible(template_id)
    text = (request.form.get("description") or "").strip()[:300]
    if not text:
        flash("Enter the text for the item.", "error")
    else:
        order = max((i.sort_order for i in template.items), default=0) + 1
        template.items.append(ChecklistTemplateItem(sort_order=order, description=text))
        db().commit()
    return redirect(url_for("main.checklist_detail", template_id=template.id))


@bp.post("/checklists/<template_id>/items/<item_id>")
def update_checklist_item(template_id, item_id):
    require_manager()
    template = _checklist_visible(template_id)
    item = _checklist_item_of(template, item_id)
    text = (request.form.get("description") or "").strip()[:300]
    if not text:
        flash("An item needs text.", "error")
    else:
        item.description = text
        db().commit()
    return redirect(url_for("main.checklist_detail", template_id=template.id))


@bp.post("/checklists/<template_id>/items/<item_id>/move")
def move_checklist_item(template_id, item_id):
    require_manager()
    template = _checklist_visible(template_id)
    item = _checklist_item_of(template, item_id)
    ordered = sorted(template.items, key=lambda i: (i.sort_order, i.description))
    index = ordered.index(item)
    step = -1 if request.form.get("direction") == "up" else 1
    if 0 <= index + step < len(ordered):
        other = ordered[index + step]
        item.sort_order, other.sort_order = other.sort_order, item.sort_order
        db().commit()
    return redirect(url_for("main.checklist_detail", template_id=template.id))


@bp.post("/checklists/<template_id>/items/<item_id>/delete")
def delete_checklist_item(template_id, item_id):
    require_manager()
    template = _checklist_visible(template_id)
    item = _checklist_item_of(template, item_id)
    template.items.remove(item)
    db().commit()
    flash("Item removed.", "ok")
    return redirect(url_for("main.checklist_detail", template_id=template.id))


# ---------------------------------------------------------------------------
# Lookups (editable lists)
# ---------------------------------------------------------------------------

@bp.get("/lookups")
def lookups_index():
    require_admin()
    return render_template("lookups.html", lists=LOOKUP_LISTS, current=None, values=[])


@bp.get("/lookups/<list_name>")
def lookups_list(list_name):
    require_admin()
    if list_name not in LOOKUP_LISTS:
        abort(404)
    values = services.lookup_options(db(), list_name, include_inactive=True)
    return render_template("lookups.html", lists=LOOKUP_LISTS, current=list_name,
                           title=LOOKUP_LISTS[list_name], values=values)


@bp.post("/lookups/<list_name>")
def lookups_add(list_name):
    require_admin()
    if list_name not in LOOKUP_LISTS:
        abort(404)
    value = (request.form.get("value") or "").strip()
    if not value:
        flash("Enter a value.", "error")
    elif services.get_lookup(db(), list_name, value):
        flash("That value already exists.", "error")
    else:
        order = len(services.lookup_options(db(), list_name, include_inactive=True)) + 1
        db().add(LookupValue(list_name=list_name, value=value, sort_order=order))
        db().commit()
        flash("Added.", "ok")
    return redirect(url_for("main.lookups_list", list_name=list_name))


@bp.post("/lookups/<list_name>/<item_id>")
def lookups_update(list_name, item_id):
    """Rename or activate/deactivate a value. Deactivated values stay on old records."""
    require_admin()
    item = db().get(LookupValue, item_id)
    if item is None or item.list_name != list_name:
        abort(404)
    action = request.form.get("action")
    if action == "toggle":
        item.active = not item.active
    elif action == "rename":
        new_value = (request.form.get("value") or "").strip()
        if new_value:
            item.value = new_value
    db().commit()
    return redirect(url_for("main.lookups_list", list_name=list_name))


# ---------------------------------------------------------------------------
# Users, workgroups, vendors
# ---------------------------------------------------------------------------

@bp.get("/users")
def users():
    require_admin()
    shown = listing.shown_columns(db(), me(), "users")
    return render_template(
        "users.html", users=list(db().scalars(listing.apply_sort("users", select(User), request.args, [User.display_name]))),
        shown=shown, headers=listing.header_cells("users", shown, request.args, "main.users"),
        column_choices=listing.choices("users"),
        workgroups=list(db().scalars(select(Workgroup).order_by(Workgroup.name))),
        properties=list(db().scalars(select(Property).order_by(Property.name))),
        roles=ROLES, memberships=_membership_roles(),
    )


def _membership_roles() -> dict:
    """(user id, property id) -> role at that property, for the users screen."""
    rows = db().execute(select(user_properties.c.user_id, user_properties.c.property_id, user_properties.c.role))
    return {(u, p): r for u, p, r in rows}


@bp.post("/users")
def create_user():
    require_admin()
    name = (request.form.get("display_name") or "").strip()
    role = request.form.get("role") or "Technician"
    try:
        rate = _rate_from_form(request.form.get("hourly_rate"))
        if not name or role not in ROLES:
            flash("Enter a name and a valid role.", "error")
        else:
            db().add(User(display_name=name, email=field(request.form, "email"),
                          mobile_phone=field(request.form, "mobile_phone"), role=role, hourly_rate=rate))
            db().commit()
            flash("User added.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(url_for("main.users"))


@bp.post("/users/<user_id>")
def update_user(user_id):
    require_admin()
    u = db().get(User, user_id)
    if u is None:
        abort(404)
    f = request.form
    if f.get("role") in ROLES:
        u.role = f["role"]
    try:
        u.hourly_rate = _rate_from_form(f.get("hourly_rate"))
    except ValueError as exc:
        _fail(str(exc))
        return redirect(url_for("main.users"))
    u.active = f.get("active") == "on"
    u.email = field(f, "email")
    u.mobile_phone = field(f, "mobile_phone")
    u.notification_email = f.get("notification_email") == "on"
    u.notification_sms = f.get("notification_sms") == "on"
    u.workgroups = list(db().scalars(select(Workgroup).where(Workgroup.id.in_(f.getlist("workgroup_ids")))))
    u.properties = list(db().scalars(select(Property).where(Property.id.in_(f.getlist("property_ids")))))
    db().flush()
    for pid in f.getlist("property_ids"):
        role = f.get(f"property_role_{pid}")
        db().execute(update(user_properties).where(
            user_properties.c.user_id == u.id, user_properties.c.property_id == pid
        ).values(role=role if role in ROLES else None))
    login_name, password = field(f, "login_name"), f.get("password") or ""
    if login_name or password:
        try:
            services.set_sign_in(u, login_name or u.login_name or "", password or None)
        except ValueError as exc:
            _fail(str(exc))
            return redirect(url_for("main.users"))
    db().commit()
    flash("User updated.", "ok")
    return redirect(url_for("main.users"))


@bp.post("/workgroups")
def create_workgroup():
    require_admin()
    name = (request.form.get("name") or "").strip()
    if name:
        db().add(Workgroup(name=name, property_id=field(request.form, "property_id")))
        db().commit()
        flash("Workgroup added.", "ok")
    return redirect(url_for("main.users"))


@bp.get("/vendors")
def vendors():
    require_manager()
    q = listing.apply_sort("vendors", select(Vendor), request.args, [Vendor.company_name])
    page = paginate_query(q)
    shown = listing.shown_columns(db(), me(), "vendors")
    return render_template("vendors.html", page=page, vendors=page.items, trades=services.lookup_options(db(), "trade"),
                           statuses=VENDOR_STATUSES, all_properties=_active_properties(),
                           shown=shown, headers=listing.header_cells("vendors", shown, request.args, "main.vendors"),
                           column_choices=listing.choices("vendors"))


@bp.post("/vendors")
def create_vendor():
    require_manager()
    f = request.form
    name = (f.get("company_name") or "").strip()
    if not name:
        flash("Enter the company name.", "error")
        return redirect(url_for("main.vendors"))
    vendor = Vendor(company_name=name, contact_name=field(f, "contact_name"), phone=field(f, "phone"),
                    email=field(f, "email"), status="Active")
    _apply_vendor(vendor, f)
    _apply_vendor_properties(vendor, f)
    db().add(vendor)
    db().commit()
    flash("Vendor added.", "ok")
    return redirect(url_for("main.vendor_detail", vendor_id=vendor.id))


@bp.get("/vendors/<vendor_id>")
def vendor_detail(vendor_id):
    require_manager()
    vendor = db().get(Vendor, vendor_id)
    if vendor is None:
        abort(404)
    choice = costs.period_from_args(request.args)
    orders = costs.scope_work_orders(db(), me(), vendor_id=vendor.id)
    report = costs.cost_report(db(), orders, choice)
    return render_template("vendor_detail.html", vendor=vendor,
                           trades=services.lookup_options(db(), "trade"), statuses=VENDOR_STATUSES,
                           documents=documents_for("vendor", vendor.id),
                           orders=orders, choice=choice, report=report, can_costs=True,
                           all_properties=_active_properties())


def _active_properties():
    return list(db().scalars(select(Property).where(Property.active.is_(True)).order_by(Property.name)))


@bp.post("/vendors/<vendor_id>")
def update_vendor(vendor_id):
    require_manager()
    vendor = db().get(Vendor, vendor_id)
    if vendor is None:
        abort(404)
    f = request.form
    vendor.active = f.get("active") == "on"
    vendor.company_name = (f.get("company_name") or vendor.company_name).strip()
    vendor.contact_name = field(f, "contact_name")
    vendor.phone = field(f, "phone")
    vendor.email = field(f, "email")
    _apply_vendor(vendor, f)
    _apply_vendor_properties(vendor, f)
    db().commit()
    flash("Vendor updated.", "ok")
    return redirect(url_for("main.vendor_detail", vendor_id=vendor.id))


def _apply_vendor_properties(vendor: Vendor, f):
    """Which properties use this vendor. None selected means every property."""
    ids = f.getlist("property_ids")
    chosen = list(db().scalars(select(Property).where(Property.id.in_(ids)))) if ids else []
    vendor.properties = chosen


def _apply_vendor(vendor: Vendor, f):
    vendor.license_number = field(f, "license_number")
    vendor.license_expires = parse_date(f.get("license_expires"))
    vendor.insurance_expires = parse_date(f.get("insurance_expires"))
    vendor.w9_on_file = f.get("w9_on_file") == "on"
    if f.get("status") in VENDOR_STATUSES:
        vendor.status = f["status"]
    vendor.trades = list(db().scalars(select(LookupValue).where(LookupValue.id.in_(f.getlist("trade_ids")))))


# ---------------------------------------------------------------------------
# Excel export
# ---------------------------------------------------------------------------

@bp.get("/export/work-orders.xlsx")
def export_work_orders():
    pid = selected_property_id()
    orders = list(db().scalars(services.visible_work_orders(me(), pid).order_by(WorkOrder.created_at)))

    wb = Workbook()
    ws = wb.active
    ws.title = "Work orders"
    headers = ["Number", "Property", "Building", "Floor", "Unit", "Room", "Asset", "Classification",
               "Priority", "Status", "Title", "Due", "Completed", "Condition", "Failure", "Action",
               "Occupancy at creation", "Assigned to", "Labor minutes", "Completion notes"]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for wo in orders:
        assigned = [_assignment_label(a) for a in wo.assignments if a.unassigned_at is None]
        ws.append([
            wo.number,
            wo.prop.name if wo.prop else "",
            wo.building.name if wo.building else "",
            wo.floor.name if wo.floor else "",
            wo.unit.unit_number if wo.unit else "",
            wo.location.name if wo.location else "",
            wo.asset.name if wo.asset else "",
            wo.classification.value if wo.classification else "",
            wo.priority,
            wo.status,
            wo.title,
            wo.due_date.isoformat() if wo.due_date else "",
            wo.completed_at.date().isoformat() if wo.completed_at else "",
            _lookup_name(wo.condition_id),
            _lookup_name(wo.failure_mode_id),
            _lookup_name(wo.action_id),
            wo.occupancy_at_creation or "",
            "; ".join(assigned),
            sum(t.minutes for t in wo.time_entries),
            wo.completion_notes or "",
        ])
    widths = [12, 26, 16, 12, 10, 20, 26, 16, 10, 14, 36, 12, 12, 22, 22, 22, 18, 30, 14, 50]
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=index).column_letter].width = width
    ws.freeze_panes = "A2"

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    filename = f"cmms-work-orders-{dt.date.today().isoformat()}.xlsx"
    return Response(
        buffer.getvalue(),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def _lookup_name(lookup_id):
    if not lookup_id:
        return ""
    item = db().get(LookupValue, lookup_id)
    return item.value if item else ""


def _assignment_label(a: WorkOrderAssignment) -> str:
    if a.assignee_type == "user" and a.user_id:
        return db().get(User, a.user_id).display_name
    if a.assignee_type == "workgroup" and a.workgroup_id:
        return "Workgroup: " + db().get(Workgroup, a.workgroup_id).name
    if a.assignee_type == "trade" and a.trade_id:
        return "Trade: " + _lookup_name(a.trade_id)
    if a.assignee_type == "vendor" and a.vendor_id:
        return "Vendor: " + db().get(Vendor, a.vendor_id).company_name
    return ""


# ---------------------------------------------------------------------------
# Service requests: public no-login form, then staff accept or reject
# ---------------------------------------------------------------------------

URGENCY_CHOICES = [("Normal", "Routine: can wait a few days"),
                   ("High", "Soon: needs attention this week"),
                   ("Emergency", "Urgent: safety, water, heat, power, or lockout")]


def _location_tree(user=None, property_id=None):
    """Property → building → floor → unit → room, as plain data for drill-down pickers.
    With a user, only that user's properties are included; without one, all active properties."""
    tree = []
    prop_q = select(Property).where(Property.active.is_(True)).order_by(Property.name)
    if property_id:
        prop_q = prop_q.where(Property.id == property_id)
    prop_ids = services.visible_property_ids(user) if user is not None else None
    if prop_ids is not None:
        prop_q = prop_q.where(Property.id.in_(prop_ids))
    for prop in db().scalars(prop_q):
        # Assets sit under the most specific place they are attached to: room, unit, floor or building.
        # Only signed-in people see them (the public request form does not).
        placed: dict[str, dict[str, list]] = {"location": {}, "unit": {}, "floor": {}, "building": {}}
        if user is not None:
            for a in db().scalars(select(Asset).where(
                    Asset.property_id == prop.id, Asset.active.is_(True)).order_by(Asset.name)):
                for level, key in (("location", a.location_id), ("unit", a.unit_id),
                                   ("floor", a.floor_id), ("building", a.building_id)):
                    if key:
                        placed[level].setdefault(key, []).append({"id": a.id, "label": a.name})
                        break

        def assets_at(level, key):
            return placed[level].get(key, [])

        buildings = []
        for b in db().scalars(select(Building).where(
                Building.property_id == prop.id, Building.active.is_(True)).order_by(Building.name)):
            floors = []
            for f in db().scalars(select(Floor).where(
                    Floor.building_id == b.id, Floor.active.is_(True)).order_by(Floor.level, Floor.name)):
                units = []
                for u in db().scalars(select(Unit).where(
                        Unit.floor_id == f.id, Unit.active.is_(True)).order_by(Unit.sort_key, Unit.unit_number)):
                    rooms = db().scalars(select(Location).where(
                        Location.unit_id == u.id, Location.active.is_(True)).order_by(Location.name))
                    units.append({"id": u.id, "label": f"Unit {u.unit_number}",
                                  "rooms": [{"id": r.id, "label": r.name, "assets": assets_at("location", r.id)}
                                            for r in rooms],
                                  "assets": assets_at("unit", u.id)})
                common = db().scalars(select(Location).where(
                    Location.floor_id == f.id, Location.unit_id.is_(None),
                    Location.active.is_(True)).order_by(Location.name))
                floors.append({"id": f.id, "label": f.name, "units": units,
                               "rooms": [{"id": r.id, "label": r.name, "assets": assets_at("location", r.id)}
                                         for r in common],
                               "assets": assets_at("floor", f.id)})
            buildings.append({"id": b.id, "label": b.name, "floors": floors,
                              "assets": assets_at("building", b.id)})
        tree.append({"id": prop.id, "label": prop.name, "buildings": buildings})
    return tree


def _where_text(record) -> str:
    return " › ".join(label for label, _kind, _id in services.location_path(db(), record))


@bp.get("/request")
def public_request_form():
    """Public form. No sign-in. The header and staff navigation are not shown."""
    return render_template("public_request.html", tree=_location_tree(), urgency=URGENCY_CHOICES,
                           values={}, error=None)


@bp.post("/request")
def public_request_submit():
    # Hidden "website" field: people don't see it, bots fill it in. Pretend success and stop.
    if request.form.get("website"):
        return redirect(url_for("main.public_request_thanks", number="RQ-000000"))
    try:
        req = services.create_request(db(), dict(request.form))
        db().commit()
    except ValueError as exc:
        db().rollback()
        return render_template("public_request.html", tree=_location_tree(), urgency=URGENCY_CHOICES,
                               values=request.form, error=str(exc)), 400
    status = notify.send_email(req.requester_email, *notify.received(req))
    req.notification_status = status
    if req.urgency == "Emergency":
        req.alert_status = notify.emergency_alert(req)
    db().commit()
    return redirect(url_for("main.public_request_thanks", number=req.number))


@bp.get("/request/<code>")
def public_request_by_code(code):
    """The request form for one property, for its own link or QR code. Only that property's places are listed."""
    prop = db().scalars(select(Property).where(Property.code == code.upper(), Property.active.is_(True))).first()
    if prop is None:
        abort(404)
    return render_template("public_request.html", tree=_location_tree(property_id=prop.id),
                           urgency=URGENCY_CHOICES, values={}, error=None, pinned=prop)


@bp.get("/request/thanks/<number>")
def public_request_thanks(number):
    req = db().scalars(select(ServiceRequest).where(ServiceRequest.number == number)).first()
    return render_template("public_thanks.html", number=number, found=req is not None)


def _visible_requests():
    emergency_first = case((ServiceRequest.urgency == "Emergency", 0), else_=1)
    q = select(ServiceRequest).order_by(emergency_first, ServiceRequest.created_at.desc())
    prop_ids = services.visible_property_ids(me())
    if prop_ids is not None:
        q = q.where(ServiceRequest.property_id.in_(prop_ids))
    return q


@bp.get("/requests")
def requests_queue():
    require_manager()
    queue = request.args.get("queue") == "review"
    status = "New" if queue else (request.args.get("status") or "New")
    q = _visible_requests()
    if queue:
        q = q.where(ServiceRequest.status == "New", ServiceRequest.needs_review.is_(True))
    elif status in REQUEST_STATUSES:
        q = q.where(ServiceRequest.status == status)
    q = listing.apply_sort("requests", q, request.args, [ServiceRequest.created_at.desc()])
    page = paginate_query(q)
    rows = page.items
    where = {r.id: _where_text(r) for r in rows}
    shown = listing.shown_columns(db(), me(), "requests")
    new_count = len(list(db().scalars(_visible_requests().where(ServiceRequest.status == "New"))))
    review_count = len(list(db().scalars(_visible_requests().where(
        ServiceRequest.status == "New", ServiceRequest.needs_review.is_(True)))))
    return render_template("requests.html", page=page, rows=rows, where=where, status=status,
                           statuses=REQUEST_STATUSES, new_count=new_count, review_count=review_count,
                           queue=queue, shown=shown,
                           headers=listing.header_cells("requests", shown, request.args, "main.requests_queue"),
                           column_choices=listing.choices("requests"))


@bp.get("/requests/<req_id>")
def request_detail(req_id):
    require_manager()
    req = db().get(ServiceRequest, req_id)
    if req is None or not services.can_see_property(me(), req.property_id):
        abort(404)
    return render_template(
        "request_detail.html", req=req, prop=db().get(Property, req.property_id), where=_where_text(req),
        classifications=services.lookup_options(db(), "classification"),
        priorities=PRIORITIES, assignee_options=assignee_options(),
    )


@bp.post("/requests/<req_id>/accept")
def accept_request(req_id):
    require_manager()
    req = db().get(ServiceRequest, req_id)
    if req is None or not services.can_see_property(me(), req.property_id):
        abort(404)
    if not services.can_manage_property(db(), me(), req.property_id):
        abort(403)
    f = request.form
    try:
        wo = services.accept_request(
            db(), req, me(), classification_id=field(f, "classification_id"),
            priority=f.get("priority") or req.urgency, assignee=parse_assignee(field(f, "assignee")),
            due_date=parse_date(f.get("due_date")))
        db().commit()
    except ValueError as exc:
        _fail(str(exc))
        return redirect(url_for("main.request_detail", req_id=req.id))
    req.notification_status = notify.send_email(req.requester_email, *notify.accepted(req, wo))
    db().commit()
    flash(f"Accepted. Created {wo.number}. Requester email: {req.notification_status}.", "ok")
    return redirect(url_for("main.request_detail", req_id=req.id))


@bp.post("/requests/<req_id>/reject")
def reject_request(req_id):
    require_manager()
    req = db().get(ServiceRequest, req_id)
    if req is None or not services.can_see_property(me(), req.property_id):
        abort(404)
    if not services.can_manage_property(db(), me(), req.property_id):
        abort(403)
    try:
        services.reject_request(db(), req, me(), request.form.get("reason", ""))
        db().commit()
    except ValueError as exc:
        _fail(str(exc))
        return redirect(url_for("main.request_detail", req_id=req.id))
    req.notification_status = notify.send_email(req.requester_email, *notify.rejected(req))
    db().commit()
    flash(f"Rejected. Requester email: {req.notification_status}.", "ok")
    return redirect(url_for("main.request_detail", req_id=req.id))


# ---------------------------------------------------------------------------
# Global search
# ---------------------------------------------------------------------------

SEARCH_LIMIT = 25


@bp.get("/search")
def search():
    """Keyword search across records. Each group follows the same visibility rules as its own page."""
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return render_template("search.html", q=q, groups=[], too_short=bool(q))
    groups = _search_groups(q, SEARCH_LIMIT)
    return render_template("search.html", q=q, groups=groups, too_short=False)


@bp.get("/search/suggest")
def search_suggest():
    """Type-ahead for the search box: up to 10 matches across record types, once 3 characters are typed."""
    q = (request.args.get("q") or "").strip()
    if len(q) < 3:
        return jsonify(items=[], all_url=None)
    groups = _search_groups(q, 10)
    items = [{"group": g["title"], "title": r["title"], "sub": r["sub"] or "", "url": r["url"]}
             for g in groups for r in g["rows"]]
    return jsonify(items=items[:10], all_url=url_for("main.search", q=q))


def _search_groups(q, limit):
    """The matching records, grouped by type, at most `limit` rows per group."""
    groups = []
    needle = f"%{q.lower()}%"
    prop_ids = services.visible_property_ids(me())

    def like(*columns):
        return or_(*[sa_func.lower(c).like(needle) for c in columns])

    def in_my_properties(query, column):
        return query if prop_ids is None else query.where(column.in_(prop_ids))

    def add(title, items):
        if items:
            groups.append({"title": title, "rows": items[:limit], "more": len(items) > limit})

    prop_rows = db().scalars(in_my_properties(select(Property).where(
        like(Property.name, Property.address)), Property.id).order_by(Property.name))
    add("Properties", [{"title": p.name, "sub": p.address,
                        "url": url_for("main.property_detail", property_id=p.id)} for p in prop_rows])

    building_rows = db().scalars(in_my_properties(select(Building).where(
        like(Building.name)), Building.property_id).order_by(Building.name))
    add("Buildings", [{"title": b.name, "sub": "Building",
                       "url": url_for("main.building_detail", building_id=b.id)} for b in building_rows])

    floor_rows = db().scalars(in_my_properties(select(Floor).where(
        like(Floor.name)), Floor.property_id).order_by(Floor.level))
    add("Floors", [{"title": f.name, "sub": "Floor",
                    "url": url_for("main.floor_detail", floor_id=f.id)} for f in floor_rows])

    unit_rows = db().scalars(in_my_properties(select(Unit).where(
        like(Unit.unit_number)), Unit.property_id).order_by(Unit.sort_key, Unit.unit_number))
    add("Units", [{"title": f"Unit {u.unit_number}",
                   "sub": f"{u.floor.name if u.floor else ''} · {u.occupancy_status}",
                   "url": url_for("main.unit_detail", unit_id=u.id)} for u in unit_rows])

    room_rows = db().scalars(in_my_properties(select(Location).where(
        like(Location.name, Location.location_type)), Location.property_id).order_by(Location.name))
    add("Rooms", [{"title": r.name, "sub": r.location_type,
                   "url": url_for("main.room_detail", room_id=r.id)} for r in room_rows])

    asset_rows = db().scalars(in_my_properties(select(Asset).where(
        like(Asset.name, Asset.make, Asset.model, Asset.serial_number)), Asset.property_id).order_by(Asset.name))
    add("Assets", [{"title": a.name, "sub": " · ".join(x for x in (a.make, a.model, a.serial_number) if x),
                    "url": url_for("main.asset_detail", asset_id=a.id)} for a in asset_rows])

    order_rows = db().scalars(services.visible_work_orders(me()).where(like(
        WorkOrder.number, WorkOrder.title, WorkOrder.description, WorkOrder.requested_by,
        WorkOrder.completion_notes)).order_by(WorkOrder.created_at.desc()))
    add("Work orders", [{"title": f"{w.number} · {w.title}", "sub": f"{w.status} · {w.priority}",
                         "url": url_for("main.work_order_detail", wo_id=w.id)} for w in order_rows])

    if me().role in ("Administrator", "Manager"):
        request_rows = db().scalars(_visible_requests().where(like(
            ServiceRequest.number, ServiceRequest.title, ServiceRequest.description,
            ServiceRequest.requester_name, ServiceRequest.requester_email)))
        add("Requests", [{"title": f"{r.number} · {r.title}", "sub": f"{r.requester_name} · {r.status}",
                          "url": url_for("main.request_detail", req_id=r.id)} for r in request_rows])

        schedule_rows = db().scalars(in_my_properties(select(PMSchedule).where(
            like(PMSchedule.name, PMSchedule.description)), PMSchedule.property_id).order_by(PMSchedule.name))
        add("PM schedules", [{"title": s.name, "sub": f"Every {s.interval_count} {s.interval_unit}",
                              "url": url_for("main.pm_schedule_detail", schedule_id=s.id)} for s in schedule_rows])

        vendor_rows = db().scalars(select(Vendor).where(like(Vendor.company_name, Vendor.contact_name,
                                                             Vendor.email)).order_by(Vendor.company_name))
        add("Vendors", [{"title": v.company_name, "sub": v.contact_name or v.email or "",
                         "url": url_for("main.vendor_detail", vendor_id=v.id)} for v in vendor_rows])

    if me().role == "Administrator":
        user_rows = db().scalars(select(User).where(like(User.display_name, User.email))
                                 .order_by(User.display_name))
        add("People", [{"title": u.display_name, "sub": u.role,
                        "url": url_for("main.user_detail", user_id=u.id)} for u in user_rows])

    return groups




# ---------------------------------------------------------------------------
# Location list view: everything below a property, building, floor, unit, or room
# ---------------------------------------------------------------------------

BROWSE_MODELS = {"property": Property, "building": Building, "floor": Floor,
                 "unit": Unit, "location": Location}


def _location_label(kind, record):
    return f"Unit {record.unit_number}" if kind == "unit" else record.name


@bp.get("/browse/<kind>/<record_id>")
def browse(kind, record_id):
    """Lists what sits under one location: the places beneath it, and all equipment,
    work orders, and PM schedules at or below it in the hierarchy."""
    model = BROWSE_MODELS.get(kind)
    if model is None:
        abort(404)
    record = db().get(model, record_id)
    if record is None:
        abort(404)
    prop_id = record.id if kind == "property" else record.property_id
    if not services.can_see_property(me(), prop_id):
        abort(404)

    sections = []
    if kind == "property":
        sections.append(("Buildings", [(b.name, "building", b.id, "Building") for b in db().scalars(
            select(Building).where(Building.property_id == record.id, Building.active.is_(True))
            .order_by(Building.name))]))
    elif kind == "building":
        sections.append(("Floors", [(f.name, "floor", f.id, "Floor") for f in db().scalars(
            select(Floor).where(Floor.building_id == record.id, Floor.active.is_(True))
            .order_by(Floor.level, Floor.name))]))
    elif kind == "floor":
        sections.append(("Units", [(f"Unit {u.unit_number}", "unit", u.id, u.occupancy_status) for u in db().scalars(
            select(Unit).where(Unit.floor_id == record.id, Unit.active.is_(True)).order_by(Unit.sort_key, Unit.unit_number))]))
        sections.append(("Common rooms", [(r.name, "location", r.id, r.location_type) for r in db().scalars(
            select(Location).where(Location.floor_id == record.id, Location.unit_id.is_(None),
                                   Location.active.is_(True)).order_by(Location.name))]))
    elif kind == "unit":
        sections.append(("Rooms", [(r.name, "location", r.id, r.location_type) for r in db().scalars(
            select(Location).where(Location.unit_id == record.id, Location.active.is_(True))
            .order_by(Location.name))]))

    # Everything at or below this place: the derived columns hold the full chain of parents.
    level_column = f"{kind}_id"
    # Each table pages on its own URL parameter so one table's page doesn't move the others.
    sections = [(title_text, paginate_list(rows, f"sec{i}")) for i, (title_text, rows) in enumerate(sections)]
    assets = [a for a in visible_assets() if getattr(a, level_column, None) == record.id]
    asset_page = paginate_list(assets, "asset_page")
    order_page = paginate_query(services.visible_work_orders(me()).where(
        getattr(WorkOrder, level_column) == record.id).order_by(WorkOrder.due_date, WorkOrder.created_at.desc()),
        "wo_page")
    schedules = []
    if me().role in ("Administrator", "Manager"):
        schedules = [s for s in db().scalars(select(PMSchedule).where(
            getattr(PMSchedule, level_column) == record.id).order_by(PMSchedule.name))
            if services.can_see_property(me(), s.property_id)]
    schedule_page = paginate_list(schedules, "pm_page")

    choice = costs.period_from_args(request.args)
    report = None
    row_costs = {}
    if can_see_costs():
        scoped = costs.scope_work_orders(db(), me(), property_id=record.id) if kind == "property" \
            else costs.scope_work_orders(db(), me(), level=kind, record_id=record.id)
        report = costs.cost_report(db(), scoped, choice)
        row_costs = {k: report.cost_by(f"{k}_id") for k in ("building", "floor", "unit", "location")}

    return render_template(
        "browse.html", kind=kind, record=record, title=_location_label(kind, record),
        sections=sections, asset_page=asset_page, order_page=order_page, schedule_page=schedule_page,
        choice=choice, report=report, row_costs=row_costs, can_costs=can_see_costs(),
        documents=documents_for(kind, record.id), can_edit=me().role != "Viewer",
        path=services.location_path(db(), record),
    )


# ---- Scanning codes and spare parts inventory ----------------------------

ENTITY_ROUTES = {
    "asset": ("main.asset_detail", "asset_id"),
    "location": ("main.room_detail", "room_id"),
    "unit": ("main.unit_detail", "unit_id"),
    "inventory": ("main.inventory_detail", "item_id"),
    "work_order": ("main.work_order_detail", "wo_id"),
}


def entity_url(kind: str, entity_id: str) -> str:
    endpoint, arg = ENTITY_ROUTES[kind]
    return url_for(endpoint, **{arg: entity_id})


def _qty(value, default=None):
    text = (value or "").strip()
    if not text:
        return default
    try:
        return round(float(text), 2)
    except ValueError:
        raise ValueError("Quantities, prices and minimums must be numbers.")


def _can_manage(property_id) -> bool:
    return services.can_manage_property(db(), me(), property_id)


def inventory_places(property_id):
    """Inventory places with stock left, for the parts form on a work order at this property."""
    rows = db().scalars(select(InventoryStock).join(InventoryItem, InventoryStock.item_id == InventoryItem.id)
                        .where(InventoryStock.property_id == property_id, InventoryStock.quantity > 0,
                               InventoryItem.active.is_(True))
                        .order_by(InventoryItem.name, InventoryStock.created_at))
    return list(rows)


@bp.app_context_processor
def _code_helpers():
    return {
        "codes_for": lambda kind, entity_id: services.codes_for(db(), kind, entity_id),
        "can_link_codes": lambda property_id: _can_manage(property_id),
        "inventory_places": inventory_places,
    }


@bp.get("/scan")
def scan():
    return render_template("scan.html")


@bp.get("/scan/lookup")
def scan_lookup():
    try:
        value = services.normalize_code(request.args.get("code", ""))
    except ValueError as exc:
        _fail(str(exc))
        return redirect(url_for("main.scan"))
    result = services.lookup_code(db(), me(), value)
    if result.status == "linked":
        flash(f"Found: {result.label}.", "ok")
        return redirect(entity_url(result.kind, result.entity.id))
    if result.status == "hidden":
        _fail("That code belongs to a record you can't see.")
        return redirect(url_for("main.scan"))
    props = [p for p in visible_properties() if _can_manage(p.id)]
    scopes = services.scope_choices(db(), me())
    return render_template(
        "scan_unknown.html", value=value, can_link=bool(props), properties=props,
        targets=services.link_targets(db(), me()), scopes=scopes,
        floor_unit_scopes=[(v, l) for v, l in scopes if v.split(":", 1)[0] in ("floor", "unit")],
        asset_types=services.lookup_options(db(), "asset_type"))


@bp.post("/scan/link")
def scan_link():
    f = request.form
    back = request.referrer or url_for("main.scan")
    try:
        kind, entity_id = f.get("entity_kind", ""), f.get("entity_id", "")
        if f.get("target"):
            kind, _, entity_id = f["target"].partition(":")
        services.attach_code(db(), me(), f.get("code", ""), kind, entity_id)
        flash("Code linked.", "ok")
        return redirect(entity_url(kind, entity_id))
    except ValueError as exc:
        _fail(str(exc))
        return redirect(back)


@bp.post("/codes/generate")
def generate_code():
    f = request.form
    back = request.referrer or url_for("main.scan")
    try:
        code = services.generate_code(db(), me(), f.get("entity_kind", ""), f.get("entity_id", ""))
        flash(f"New code {code.value} added. Print a label for it.", "ok")
        return redirect(entity_url(f["entity_kind"], f["entity_id"]))
    except ValueError as exc:
        _fail(str(exc))
        return redirect(back)


@bp.get("/labels")
def labels():
    """Printable labels for codes: a QR code and a Code 128 barcode for each, with the record's name."""
    ids = [i for i in (request.args.get("codes") or "").split(",") if i][:200]
    style = request.args.get("style", "qr")
    rows = []
    for code_id in ids:
        code = db().get(Code, code_id)
        if code is None:
            continue
        entity = services.load_entity(db(), code.entity_type, code.entity_id)
        if entity is None or not services.can_see_entity(db(), me(), code.entity_type, entity):
            continue
        rows.append({
            "value": code.value,
            "name": services.entity_label(code.entity_type, entity),
            "kind": services.ENTITY_KIND_LABELS.get(code.entity_type, ""),
            "qr": services.qr_svg(code.value),
            "barcode": services.barcode_svg(code.value),
        })
    if not rows:
        _fail("No printable codes were found. Only codes for records you can see can be printed.")
        return redirect(url_for("main.scan"))
    return render_template("labels.html", rows=rows, style=style)


@bp.post("/codes/<code_id>/remove")
def remove_code(code_id):
    back = request.referrer or url_for("main.scan")
    try:
        services.remove_code(db(), me(), code_id)
        flash("Code removed.", "ok")
    except ValueError as exc:
        _fail(str(exc))
    return redirect(back)


@bp.post("/scan/create")
def scan_create():
    f = request.form
    raw = f.get("code", "")
    kind = f.get("kind", "")
    try:
        value = services.normalize_code(raw)
        if services.find_code(db(), value) is not None:
            raise ValueError("That code is already linked to a record.")
        if kind == "asset":
            data = _asset_fields(f)
            if not data["name"] or not data["asset_type_id"]:
                raise ValueError("Name and asset type are required.")
            scope = services.scope_from_choice(db(), f.get("where", ""))
            record = Asset(active=True, **scope, **data)
            prop_id = scope["property_id"]
        elif kind == "location":
            name = (f.get("name") or "").strip()
            if not name:
                raise ValueError("Enter a room or area name.")
            level, _, target = f.get("where", "").partition(":")
            if level == "floor":
                floor = db().get(Floor, target)
                if floor is None:
                    raise ValueError("Choose a floor.")
                record = Location(property_id=floor.property_id, floor_id=floor.id, unit_id=None)
            elif level == "unit":
                unit = db().get(Unit, target)
                if unit is None:
                    raise ValueError("Choose a unit.")
                record = Location(property_id=unit.property_id, floor_id=unit.floor_id, unit_id=unit.id)
            else:
                raise ValueError("Rooms and areas go on a floor or inside a unit.")
            record.name = name
            record.location_type = (f.get("location_type") or "").strip() or "Room"
            prop_id = record.property_id
        elif kind == "inventory":
            record = _new_inventory_item(f.get("property_id", ""), f)
            prop_id = record.property_id
        else:
            raise ValueError("Choose what to create.")
        if not services.can_see_property(me(), prop_id) or not _can_manage(prop_id):
            raise ValueError("Only a manager or administrator can create records here.")
        db().add(record)
        db().flush()
        services.attach_code(db(), me(), value, kind, record.id)
        flash("Created and linked the code.", "ok")
        return redirect(entity_url(kind, record.id))
    except ValueError as exc:
        db().rollback()
        _fail(str(exc))
        return redirect(url_for("main.scan_lookup", code=raw))


def _new_inventory_item(property_id: str, f) -> InventoryItem:
    prop = db().get(Property, property_id) if property_id else None
    if prop is None:
        raise ValueError("Choose a property.")
    if not services.can_see_property(me(), prop.id):
        raise ValueError("You don't have access to that property.")
    name = (f.get("name") or "").strip()
    if not name:
        raise ValueError("Enter a name for the item.")
    return InventoryItem(
        property_id=prop.id, name=name,
        item_number=(f.get("item_number") or "").strip() or None,
        description=(f.get("description") or "").strip() or None,
        minimum_quantity=_qty(f.get("minimum_quantity"), 0.0), active=True)


@bp.get("/inventory")
def inventory():
    pid = selected_property_id()
    show_inactive = request.args.get("inactive") == "1"
    q = select(InventoryItem).where(InventoryItem.active.is_(not show_inactive))
    prop_ids = [pid] if pid else services.visible_property_ids(me())
    if prop_ids is not None:
        q = q.where(InventoryItem.property_id.in_(prop_ids))
    search = (request.args.get("q") or "").strip()
    if search:
        like = f"%{search}%"
        q = q.where(or_(InventoryItem.name.ilike(like), InventoryItem.item_number.ilike(like),
                        InventoryItem.description.ilike(like)))
    q = listing.apply_sort("inventory", q, request.args, [InventoryItem.name])
    low = request.args.get("low") == "1"
    if low:
        # Low stock: a minimum is set and the total on hand is at or below it. Not paged, since
        # the list is short.
        all_items = list(db().scalars(q))
        totals = {it.id: services.total_on_hand(it, db()) for it in all_items}
        items = [it for it in all_items if it.minimum_quantity and totals[it.id] <= it.minimum_quantity]
        page = None
    else:
        page = paginate_query(q)
        items = page.items
        totals = {it.id: services.total_on_hand(it, db()) for it in items}
    manage = [p for p in visible_properties() if _can_manage(p.id)]
    shown = listing.shown_columns(db(), me(), "inventory")
    can_manage_ids = {it.id for it in items if _can_manage(it.property_id)}
    return render_template("inventory.html", page=page, items=items, totals=totals, low=low,
                           search=search, clear_url=_clear_search_url(),
                           selected=pid, show_inactive=show_inactive, properties=visible_properties(),
                           manage_properties=manage, shown=shown,
                           headers=listing.header_cells("inventory", shown, request.args, "main.inventory"),
                           column_choices=listing.choices("inventory"), can_manage_ids=can_manage_ids)


@bp.post("/inventory")
def create_inventory():
    try:
        item = _new_inventory_item(request.form.get("property_id", ""), request.form)
        if not _can_manage(item.property_id):
            raise ValueError("Only a manager or administrator can add inventory.")
        db().add(item)
        db().commit()
        flash("Inventory item added. Now add the places it's stored.", "ok")
        return redirect(url_for("main.inventory_detail", item_id=item.id))
    except ValueError as exc:
        db().rollback()
        _fail(str(exc))
        return redirect(url_for("main.inventory"))


@bp.get("/inventory/<item_id>")
def inventory_detail(item_id):
    item = db().get(InventoryItem, item_id)
    if item is None or not services.can_see_property(me(), item.property_id):
        abort(404)
    stock = list(db().scalars(select(InventoryStock).where(InventoryStock.item_id == item.id)
                              .order_by(InventoryStock.created_at)))
    return render_template(
        "inventory_detail.html", item=item, stock=stock,
        total=services.total_on_hand(item, db()), value=services.stock_value(item, db()),
        property_name=db().get(Property, item.property_id).name,
        can_edit=_can_manage(item.property_id),
        rooms=list(db().scalars(select(Location).where(Location.property_id == item.property_id,
                                                       Location.active.is_(True)).order_by(Location.name))))


@bp.post("/inventory/<item_id>")
def update_inventory(item_id):
    item = db().get(InventoryItem, item_id)
    if item is None or not services.can_see_property(me(), item.property_id):
        abort(404)
    if not _can_manage(item.property_id):
        _fail("Only a manager or administrator can change inventory.")
        return redirect(url_for("main.inventory_detail", item_id=item.id))
    f = request.form
    try:
        name = (f.get("name") or "").strip()
        if not name:
            raise ValueError("Enter a name for the item.")
        item.name = name
        item.item_number = (f.get("item_number") or "").strip() or None
        item.description = (f.get("description") or "").strip() or None
        item.minimum_quantity = _qty(f.get("minimum_quantity"), 0.0)
        item.active = f.get("active") == "1"
        db().commit()
        flash("Saved.", "ok")
    except ValueError as exc:
        db().rollback()
        _fail(str(exc))
    return redirect(url_for("main.inventory_detail", item_id=item_id))


@bp.post("/inventory/<item_id>/stock")
def add_stock_place(item_id):
    item = db().get(InventoryItem, item_id)
    if item is None or not services.can_see_property(me(), item.property_id):
        abort(404)
    if not _can_manage(item.property_id):
        _fail("Only a manager or administrator can change inventory.")
        return redirect(url_for("main.inventory_detail", item_id=item.id))
    f = request.form
    try:
        services.check_stock_place(db(), item, f.get("location_id") or None)
        row = InventoryStock(
            property_id=item.property_id, item_id=item.id, location_id=f.get("location_id") or None,
            row=(f.get("row") or "").strip() or None, bin=(f.get("bin") or "").strip() or None,
            quantity=_qty(f.get("quantity"), 0.0), unit_price=_qty(f.get("unit_price")))
        if row.quantity < 0:
            raise ValueError("Quantity can't be negative.")
        db().add(row)
        db().commit()
        flash("Stock location added.", "ok")
    except ValueError as exc:
        db().rollback()
        _fail(str(exc))
    return redirect(url_for("main.inventory_detail", item_id=item_id))


@bp.post("/inventory/<item_id>/stock/<stock_id>")
def update_stock_place(item_id, stock_id):
    """Change a place's price, row or bin, or record a stock change with a reason."""
    item = db().get(InventoryItem, item_id)
    row = db().get(InventoryStock, stock_id)
    if item is None or row is None or row.item_id != item.id or not services.can_see_property(me(), item.property_id):
        abort(404)
    if not _can_manage(item.property_id):
        _fail("Only a manager or administrator can change inventory.")
        return redirect(url_for("main.inventory_detail", item_id=item_id))
    f = request.form
    try:
        services.check_stock_place(db(), item, f.get("location_id") or None)
        row.location_id = f.get("location_id") or None
        row.row = (f.get("row") or "").strip() or None
        row.bin = (f.get("bin") or "").strip() or None
        row.unit_price = _qty(f.get("unit_price"))
        change = _qty(f.get("change"), 0.0)
        if change:
            reason = (f.get("reason") or "").strip()
            if not reason:
                raise ValueError("Give a reason for a stock change, such as 'received PO 1234'.")
            new_qty = round((row.quantity or 0) + change, 2)
            if new_qty < 0:
                raise ValueError(f"Only {row.quantity:g} here, so you can't remove {-change:g}.")
            row.quantity = new_qty
            db().info["change_reason"] = reason
        db().commit()
        flash("Saved.", "ok")
    except ValueError as exc:
        db().rollback()
        _fail(str(exc))
    return redirect(url_for("main.inventory_detail", item_id=item_id))


@bp.post("/inventory/<item_id>/stock/<stock_id>/delete")
def delete_stock_place(item_id, stock_id):
    item = db().get(InventoryItem, item_id)
    row = db().get(InventoryStock, stock_id)
    if item is None or row is None or row.item_id != item.id or not services.can_see_property(me(), item.property_id):
        abort(404)
    if not _can_manage(item.property_id):
        _fail("Only a manager or administrator can change inventory.")
    elif (row.quantity or 0) > 0:
        _fail("Remove the stock from this place first, so the count stays right.")
    else:
        db().delete(row)
        db().commit()
        flash("Stock location removed.", "ok")
    return redirect(url_for("main.inventory_detail", item_id=item_id))
