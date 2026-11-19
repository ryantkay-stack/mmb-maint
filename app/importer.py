"""CSV import for vendors, assets, PM schedules and parts.

Two steps, so nothing is saved by accident:
  1. check(): reads the file and reports every problem by line number. Nothing is written.
  2. apply(): saves the rows from a checked file. It refuses to run if any row has a problem.

Rows that match an existing record (same vendor name, same asset name in the same place, same
PM name for the same asset, same part number) update that record. Blank cells never erase data.

Dates may be 2026-12-31 or 12/31/2026. Yes/no columns accept yes, no, y, n, true, false, 1, 0.
Places are named (building, floor, unit_number, location). Each name must already exist in the
property you pick. Assets and PM schedules are attached to that property.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import func, select

from .models import (
    Asset, Building, Floor, INTERVAL_UNITS, InventoryItem, Location, LookupValue, PMSchedule,
    PRIORITIES, Property, SEASON_CHOICES, Unit, Vendor, utcnow,
)

CLEAR = object()           # marks a field to empty on an existing record
CLEAR_TEXT = "[clear]"    # what the user types in a cell to empty it
XLSX_MAGIC = b"PK\x03\x04"

TEMPLATE_DIR = Path(__file__).parent / "import_templates"

# kind -> (label, required columns, optional columns, key description)
SPECS = {
    "vendors": {
        "label": "Vendors",
        "required": ["company_name"],
        "optional": ["id", "contact_name", "phone", "email", "license_number", "license_expires",
                     "insurance_expires", "w9_on_file", "status"],
        "matches": "record ID, or company name (not case sensitive)",
    },
    "assets": {
        "label": "Assets",
        "required": ["name", "asset_type"],
        "optional": ["id", "make", "model", "serial_number", "install_date", "warranty_expires",
                     "expected_life_years", "certificate_expires", "inspection_due", "building",
                     "floor", "unit_number", "location", "parent_asset", "active"],
        "matches": "record ID, or asset name in the same place",
    },
    "pm_schedules": {
        "label": "PM schedules",
        "required": ["name", "interval_count", "interval_unit", "next_due_date"],
        "optional": ["id", "description", "asset", "location", "unit_number", "floor", "building",
                     "priority", "season", "custom_months", "active"],
        "matches": "record ID, or schedule name for the same asset",
    },
    "parts": {
        "label": "Parts",
        "required": ["name"],
        "optional": ["id", "item_number", "description", "minimum_quantity", "active"],
        "matches": "record ID, or part number (or name, when no part number)",
    },
}

CLEARABLE = {
    "vendors": ["contact_name", "phone", "email", "license_number", "license_expires", "insurance_expires"],
    "assets": ["make", "model", "serial_number", "install_date", "warranty_expires",
               "expected_life_years", "certificate_expires", "inspection_due"],
    "pm_schedules": ["description", "custom_months"],
    "parts": ["item_number", "description", "minimum_quantity"],
}

YES_VALUES = {"yes", "y", "true", "1"}
NO_VALUES = {"no", "n", "false", "0"}


@dataclass
class RowResult:
    line: int                     # line number in the file (the header is line 1)
    action: str                   # "create", "update" or "error"
    problems: list[str] = field(default_factory=list)
    values: dict = field(default_factory=dict)
    existing_id: str | None = None
    label: str = ""               # the row's name, for the report


@dataclass
class Report:
    kind: str
    property_id: str
    file_problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    rows: list[RowResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.file_problems and bool(self.rows) and all(r.action != "error" for r in self.rows)


    def counts(self) -> dict:
        out = {"create": 0, "update": 0, "error": 0}
        for r in self.rows:
            out[r.action] += 1
        return out


def template_path(kind: str) -> Path:
    return TEMPLATE_DIR / f"{kind}.csv"


def template_text(kind: str) -> str:
    return template_path(kind).read_text(encoding="utf-8")


# Plain-language guide to each column: what it means, what to type, and an example.
ID_GUIDE = ("Record ID", "Filled in automatically when you export. Keep it to update that exact record, "
            "even if you change its name. Leave it blank to add a new record.", "3f2a9c1e-7b44-4d0a-9e51-2c8f0b6a7d10")
COLUMN_GUIDE = {
    "vendors": {
        "company_name": ("Company name", "The company's name as people will know it.", "Riverside Plumbing Co."),
        "contact_name": ("Contact person", "Who to call at the company.", "Dana Ortiz"),
        "phone": ("Phone", "A phone number.", "215-555-0142"),
        "email": ("Email", "An email address.", "dana@example.com"),
        "license_number": ("License number", "The company's license number, if it has one.", "PA-PL-20391"),
        "license_expires": ("License expiry date", "When the license runs out. Use 2027-06-30 or 6/30/2027.", "2027-06-30"),
        "insurance_expires": ("Insurance expiry date", "When the insurance runs out.", "2027-01-15"),
        "w9_on_file": ("Tax form on file?", "Type yes if the company's W-9 tax form is on file, otherwise no.", "yes"),
        "status": ("Status", "Active, Inactive or Do not use. Leave blank for Active.", "Active"),
    },
    "assets": {
        "name": ("Asset name", "What the equipment is called. Keep it short and clear.", "Passenger elevator 1"),
        "asset_type": ("Type", "Must match a type in the app's list (Lists in the Admin menu).", "Elevator"),
        "make": ("Brand (make)", "The manufacturer.", "Otis"),
        "model": ("Model", "The model number or name from the nameplate.", "Gen2"),
        "serial_number": ("Serial number", "From the nameplate. Leave blank if unknown.", "OT-7781"),
        "install_date": ("Installed on", "Use 2019-05-14 or 5/14/2019.", "2019-05-14"),
        "warranty_expires": ("Warranty ends", "Leave blank if there is no warranty.", "2024-05-14"),
        "expected_life_years": ("Expected life (years)", "A whole number of years.", "15"),
        "certificate_expires": ("Certificate expires", "For regulated equipment such as elevators and fire pumps.", "2027-02-28"),
        "inspection_due": ("Next inspection due", "The date of the next required inspection.", "2026-12-15"),
        "building": ("Building", "The building name, exactly as it appears in the app.", "Main building"),
        "floor": ("Floor", "The floor name, exactly as it appears in the app.", "Floor 3"),
        "unit_number": ("Unit", "The unit number, if the equipment is inside a unit.", "305"),
        "location": ("Room or area", "A room or area on that floor or in that unit.", "Laundry room"),
        "parent_asset": ("Part of (another asset)", "Name of the larger equipment this belongs to, if any.", "Hallway HVAC unit"),
        "active": ("In use?", "Type yes, or no to hide it.", "yes"),
    },
    "pm_schedules": {
        "name": ("Task name", "What the maintenance is, in a few words.", "Replace HVAC filter"),
        "description": ("Instructions", "Anything the technician should know.", "Replace the filter and check the drain line"),
        "asset": ("Equipment", "The asset this task is for, exactly as named in the Assets file.", "Hallway HVAC unit"),
        "location": ("Room or area", "Use this when the task is for a room rather than one piece of equipment.", "Laundry room"),
        "unit_number": ("Unit", "The unit number, if the task is for a unit.", "305"),
        "floor": ("Floor", "The floor name.", "Floor 3"),
        "building": ("Building", "The building name.", "Main building"),
        "priority": ("Priority", "Emergency, High, Normal or Low. Leave blank for Normal.", "Normal"),
        "interval_count": ("Repeat every (number)", "How many of the units below. Whole number.", "3"),
        "interval_unit": ("Repeat every (unit)", "days, weeks or months.", "months"),
        "next_due_date": ("Next due", "The next date the task is due. Use 2026-12-01 or 12/1/2026.", "2026-12-01"),
        "season": ("Only in season", "Year-round, Spring, Summer, Fall, Winter or Custom. Leave blank for Year-round.", "Year-round"),
        "custom_months": ("Months (custom only)", "Only when Season is Custom. Month numbers separated by commas, such as 3,4,5.", "3,4,9,10"),
        "active": ("Active?", "Type yes to run the task, or no to pause it.", "yes"),
    },
    "parts": {
        "name": ("Part name", "What the part is called.", "1-inch HVAC filter"),
        "item_number": ("Part number", "The number on the box or in the catalog. Helps avoid duplicates.", "FLT-1IN-16x25"),
        "description": ("Description", "Anything else useful.", "MERV 8 pleated filter"),
        "minimum_quantity": ("Keep at least", "The lowest amount to keep in stock. Use a number.", "12"),
        "active": ("In use?", "Type yes, or no to hide it.", "yes"),
    },
}


def column_help(kind: str) -> list[dict]:
    """Every column the user can fill in, in plain words, for the template page."""
    spec = SPECS[kind]
    guide = dict(COLUMN_GUIDE[kind], id=ID_GUIDE)
    out = []
    for col in spec["required"] + spec["optional"]:
        label, what, example = guide[col]
        out.append({"column": col, "label": label, "what": what, "example": example,
                    "required": col in spec["required"]})
    return out


def summary_sentence(report: Report) -> str:
    """One plain sentence describing what will happen, for the top of the check page."""
    if report.file_problems and not report.rows:
        return "The file could not be checked. See the message above."
    c = report.counts()
    parts = []
    if c["create"]:
        parts.append(f"{c['create']} new")
    if c["update"]:
        parts.append(f"{c['update']} to update")
    if c["error"]:
        parts.append(f"{c['error']} to fix")
    if not parts:
        return "There is nothing to import."
    text = ", ".join(parts) + "."
    if c["error"]:
        text += " Nothing will be saved until every row is fixed."
    return text


# ---- Reading the file -----------------------------------------------------------------------

def _xlsx_text(value) -> str:
    """One Excel cell as plain text, the same way a CSV cell would look."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def read_table(raw: bytes) -> tuple[list[list[str]] | None, str | None]:
    """Returns (rows of text cells, None), or (None, message) when the file cannot be opened.
    Accepts CSV (UTF-8) and Excel (.xlsx). In Excel, the sheet called 'Records' is used if present."""
    if raw[:4] == XLSX_MAGIC:
        from openpyxl import load_workbook
        try:
            wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        except Exception:
            return None, "This Excel file could not be opened. Save it again as .xlsx, or use a CSV file instead."
        sheet = wb["Records"] if "Records" in wb.sheetnames else wb.worksheets[0]
        table = [[_xlsx_text(v) for v in row] for row in sheet.iter_rows(values_only=True)]
        wb.close()
        return table, None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None, ("This file could not be opened. In Excel, choose File > Save As and pick "
                      "'CSV UTF-8 (Comma delimited)', or save it as .xlsx.")
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text))], None


def read_rows(raw: bytes, kind: str) -> tuple[list[str], list[tuple[int, dict]], list[str], bool, list[str]]:
    """Returns (headers, [(line_number, row_dict)], problems, fatal, warnings).
    fatal means the file cannot be read at all, so rows are not checked.
    warnings are shown to the user but never stop the import."""
    problems = []
    warnings = []
    table, error = read_table(raw)
    if error:
        return [], [], [error], True, []
    # Skip blank lines at the top, which are common in exported Excel files.
    while table and not any(c for c in table[0]):
        table.pop(0)
    if not table:
        return [], [], ["This file is empty. Download the template, fill it in, and upload it again."], True, []
    headers = [h.lower() for h in table[0]]
    spec = SPECS[kind]
    known = set(spec["required"]) | set(spec["optional"])
    fatal = False
    for need in spec["required"]:
        if need not in headers:
            problems.append(f"The column named '{need}' is missing from the top row. "
                            "Download the template to see the right column names.")
            fatal = True
    unknown = [h for h in headers if h and h not in known]
    if unknown:
        warnings.append("These columns are not used and will be skipped: " + ", ".join(unknown) + ".")
    if len(set(h for h in headers if h)) != len([h for h in headers if h]):
        problems.append("Two columns have the same name. Keep one of each.")
        fatal = True
    rows = []
    for line, cells in enumerate(table[1:], start=2):
        if not any(c.strip() for c in cells):
            continue  # blank line
        row = {h: (cells[i].strip() if i < len(cells) else "") for i, h in enumerate(headers) if h}
        rows.append((line, row))
    if not rows and not fatal:
        problems.append("There are no rows to import. Add one row under the column names.")
    return headers, rows, problems, fatal, warnings


# ---- Cell parsing ---------------------------------------------------------------------------

def parse_date(text: str) -> dt.date:
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    raise ValueError("use a date such as 2026-12-31 or 12/31/2026")


def parse_yes_no(text: str, default: bool) -> bool:
    t = text.strip().lower()
    if not t:
        return default
    if t in YES_VALUES:
        return True
    if t in NO_VALUES:
        return False
    raise ValueError("use yes or no")


def parse_positive_int(text: str, minimum: int = 1) -> int:
    try:
        n = int(text)
    except ValueError:
        raise ValueError("use a whole number")
    if n < minimum:
        raise ValueError(f"use a number of {minimum} or more")
    return n


def parse_number(text: str) -> float:
    try:
        n = float(text)
    except ValueError:
        raise ValueError("use a number")
    if n < 0:
        raise ValueError("use zero or more")
    return n


def _cell(row: dict, key: str) -> str:
    return (row.get(key) or "").strip()


# ---- Place lookups inside one property ---------------------------------------------------------

class Places:
    """Finds buildings, floors, units and locations by name inside one property."""

    def __init__(self, session, property_id: str):
        self.session = session
        self.property_id = property_id
        self._cache: dict = {}

    def building(self, name: str) -> Building | None:
        return self.session.scalar(select(Building).where(
            Building.property_id == self.property_id, func.lower(Building.name) == name.lower()))

    def floor(self, name: str, building: Building | None) -> Floor | None:
        q = select(Floor).where(Floor.building_id.in_(
            [building.id] if building else select(Building.id).where(Building.property_id == self.property_id)))
        return self.session.scalar(q.where(func.lower(Floor.name) == name.lower()))

    def unit(self, number: str) -> Unit | None:
        return self.session.scalar(select(Unit).where(
            Unit.property_id == self.property_id, Unit.unit_number == number))

    def location(self, name: str, floor: Floor | None, unit: Unit | None) -> Location | None:
        q = select(Location).where(Location.property_id == self.property_id,
                                   func.lower(Location.name) == name.lower())
        if unit is not None:
            q = q.where(Location.unit_id == unit.id)
        elif floor is not None:
            q = q.where(Location.floor_id == floor.id, Location.unit_id.is_(None))
        return self.session.scalar(q)

    def asset(self, name: str) -> Asset | None:
        return self.session.scalar(select(Asset).where(
            Asset.property_id == self.property_id, func.lower(Asset.name) == name.lower()))

    def resolve_place(self, row: dict, problems: list[str]) -> dict:
        """Turns building / floor / unit_number / location into the ids a record needs."""
        ids = {"building_id": None, "floor_id": None, "unit_id": None, "location_id": None}
        building = floor = unit = None
        if _cell(row, "building"):
            building = self.building(_cell(row, "building"))
            if building is None:
                problems.append(f"Building '{_cell(row, 'building')}' is not in this property.")
            else:
                ids["building_id"] = building.id
        if _cell(row, "floor"):
            floor = self.floor(_cell(row, "floor"), building)
            if floor is None:
                problems.append(f"Floor '{_cell(row, 'floor')}' is not found"
                                + (f" in {building.name}." if building else " in this property."))
            else:
                ids["floor_id"] = floor.id
                ids["building_id"] = floor.building_id
        if _cell(row, "unit_number"):
            unit = self.unit(_cell(row, "unit_number"))
            if unit is None:
                problems.append(f"Unit '{_cell(row, 'unit_number')}' is not in this property.")
            else:
                ids["unit_id"] = unit.id
                ids["floor_id"] = unit.floor_id or ids["floor_id"]
                ids["building_id"] = unit.building_id or ids["building_id"]
        if _cell(row, "location"):
            loc = self.location(_cell(row, "location"), floor, unit)
            if loc is None:
                problems.append(f"The room or area '{_cell(row, 'location')}' is not on that floor or in that unit. Check the spelling, or add it in the app first.")
            else:
                ids["location_id"] = loc.id
                ids["floor_id"] = loc.floor_id or ids["floor_id"]
                ids["unit_id"] = loc.unit_id or ids["unit_id"]
        return ids


# ---- Checking one kind of row --------------------------------------------------------------------

def check(session, kind: str, property_id: str, raw: bytes) -> Report:
    """Reads the file and checks every row. Writes nothing."""
    if kind not in SPECS:
        raise ValueError(f"Unknown import type '{kind}'.")
    report = Report(kind=kind, property_id=property_id)
    prop = session.get(Property, property_id)
    if prop is None:
        report.file_problems.append("Choose the property these records belong to, then try again.")
        return report
    _, rows, problems, fatal, warnings = read_rows(raw, kind)
    report.file_problems.extend(problems)
    report.warnings.extend(warnings)
    if fatal:
        return report
    checker = {"vendors": _check_vendor, "assets": _check_asset,
               "pm_schedules": _check_pm, "parts": _check_part}[kind]
    seen: set[str] = set()
    for line, row in rows:
        clears = [c for c in CLEARABLE[kind] if row.get(c, "").strip().lower() == CLEAR_TEXT]
        checked = {k: ("" if v.strip().lower() == CLEAR_TEXT else v) for k, v in row.items()}
        result = checker(session, property_id, checked)
        result.line = line
        for col in clears:
            result.values[col] = CLEAR
        id_text = _cell(row, "id")
        if id_text and not result.problems:
            record = _record_by_id(session, kind, property_id, id_text)
            if record is None:
                result.problems.append("This ID does not belong to a record in this property. Export the "
                                       "records again and use the ID from that file, or leave the ID blank "
                                       "to add a new record.")
                result.action = "error"
            else:
                result.action = "update"
                result.existing_id = record.id
        elif id_text and result.problems:
            result.action = "error"
        key = _duplicate_key(kind, row)
        if key and key in seen:
            result.problems.append("This row repeats an earlier row in the file.")
            result.action = "error"
        if key:
            seen.add(key)
        report.rows.append(result)
    return report


def _record_by_id(session, kind: str, property_id: str, record_id: str):
    """The existing record with this ID, if it belongs to the property. Otherwise None."""
    if kind == "vendors":
        vendor = session.get(Vendor, record_id)
        if vendor is not None and any(p.id == property_id for p in vendor.properties):
            return vendor
        return None
    model = {"assets": Asset, "pm_schedules": PMSchedule, "parts": InventoryItem}[kind]
    record = session.get(model, record_id)
    return record if record is not None and record.property_id == property_id else None


def _duplicate_key(kind: str, row: dict) -> str | None:
    if _cell(row, "id"):
        return "id:" + _cell(row, "id")
    if kind == "vendors":
        return _cell(row, "company_name").lower() or None
    if kind == "parts":
        return (_cell(row, "item_number") or _cell(row, "name")).lower() or None
    if kind == "assets":
        return "|".join([_cell(row, "name").lower(), _cell(row, "building").lower(), _cell(row, "floor").lower(),
                         _cell(row, "unit_number"), _cell(row, "location").lower()])
    if kind == "pm_schedules":
        return "|".join([_cell(row, "name").lower(), _cell(row, "asset").lower()])
    return None


def _check_vendor(session, property_id, row) -> RowResult:
    problems, values = [], {}
    name = _cell(row, "company_name")
    result = RowResult(line=0, action="create", label=name)
    if not name:
        problems.append("Company name is required.")
    values["company_name"] = name
    for col in ("contact_name", "phone", "email", "license_number"):
        if _cell(row, col):
            values[col] = _cell(row, col)
    for col in ("license_expires", "insurance_expires"):
        if _cell(row, col):
            try:
                values[col] = parse_date(_cell(row, col))
            except ValueError as e:
                problems.append(f"{col}: {e}.")
    try:
        values["w9_on_file"] = parse_yes_no(_cell(row, "w9_on_file"), default=False)
    except ValueError as e:
        problems.append(f"w9_on_file: {e}.")
    status = _cell(row, "status") or "Active"
    from .models import VENDOR_STATUSES
    if status not in VENDOR_STATUSES:
        problems.append(f"status: use one of {', '.join(VENDOR_STATUSES)}.")
    values["status"] = status
    existing = session.scalar(select(Vendor).where(func.lower(Vendor.company_name) == name.lower())) if name else None
    if existing is not None:
        result.action = "update"
        result.existing_id = existing.id
    result.values = values
    result.problems = problems
    if problems:
        result.action = "error"
    return result


def _check_asset(session, property_id, row) -> RowResult:
    problems, values = [], {}
    name = _cell(row, "name")
    result = RowResult(line=0, action="create", label=name)
    places = Places(session, property_id)
    if not name:
        problems.append("Name is required.")
    type_name = _cell(row, "asset_type")
    type_row = session.scalar(select(LookupValue).where(
        LookupValue.list_name == "asset_type", func.lower(LookupValue.value) == type_name.lower())) if type_name else None
    if type_row is None:
        problems.append(f"The type '{type_name}' is not on the list of asset types. Check the spelling, "
                        "or ask someone who can edit lists to add it under Lists in the Admin menu.")
    else:
        values["asset_type_id"] = type_row.id
    for col in ("make", "model", "serial_number"):
        if _cell(row, col):
            values[col] = _cell(row, col)
    for col in ("install_date", "warranty_expires", "certificate_expires", "inspection_due"):
        if _cell(row, col):
            try:
                values[col] = parse_date(_cell(row, col))
            except ValueError as e:
                problems.append(f"{col}: {e}.")
    if _cell(row, "expected_life_years"):
        try:
            values["expected_life_years"] = parse_positive_int(_cell(row, "expected_life_years"))
        except ValueError as e:
            problems.append(f"expected_life_years: {e}.")
    try:
        values["active"] = parse_yes_no(_cell(row, "active"), default=True)
    except ValueError as e:
        problems.append(f"active: {e}.")
    values.update(places.resolve_place(row, problems))
    if _cell(row, "parent_asset"):
        parent = places.asset(_cell(row, "parent_asset"))
        if parent is None:
            problems.append(f"Parent asset '{_cell(row, 'parent_asset')}' is not in this property. Import it first.")
        else:
            values["parent_asset_id"] = parent.id
    values["name"] = name
    values["property_id"] = property_id
    existing = session.scalar(select(Asset).where(
        Asset.property_id == property_id, func.lower(Asset.name) == name.lower(),
        Asset.location_id == values.get("location_id"),
        Asset.unit_id == values.get("unit_id"),
        Asset.floor_id == values.get("floor_id"))) if name and not problems else None
    if existing is not None:
        result.action = "update"
        result.existing_id = existing.id
    result.values = values
    result.problems = problems
    if problems:
        result.action = "error"
    return result


def _check_pm(session, property_id, row) -> RowResult:
    problems, values = [], {}
    name = _cell(row, "name")
    result = RowResult(line=0, action="create", label=name)
    places = Places(session, property_id)
    if not name:
        problems.append("Name is required.")
    values["name"] = name
    values["description"] = _cell(row, "description") or None
    try:
        count = parse_positive_int(_cell(row, "interval_count"))
        values["interval_count"] = count
    except ValueError as e:
        problems.append(f"interval_count: {e}.")
    unit = _cell(row, "interval_unit").lower()
    if unit not in INTERVAL_UNITS:
        problems.append(f"interval_unit: use one of {', '.join(INTERVAL_UNITS)}.")
    else:
        values["interval_unit"] = unit
    try:
        values["next_due_date"] = parse_date(_cell(row, "next_due_date"))
    except ValueError as e:
        problems.append(f"next_due_date: {e}.")
    priority = _cell(row, "priority") or "Normal"
    if priority not in PRIORITIES:
        problems.append(f"priority: use one of {', '.join(PRIORITIES)}.")
    values["priority"] = priority
    season = _cell(row, "season") or "Year-round"
    if season not in SEASON_CHOICES:
        problems.append(f"season: use one of {', '.join(SEASON_CHOICES)}.")
    values["season"] = season
    if season == "Custom":
        months = _cell(row, "custom_months")
        if not months:
            problems.append("custom_months is needed when season is Custom, for example 3,4,5.")
        values["custom_months"] = months or None
    try:
        values["active"] = parse_yes_no(_cell(row, "active"), default=True)
    except ValueError as e:
        problems.append(f"active: {e}.")
    values.update(places.resolve_place(row, problems))
    values["asset_id"] = None
    if _cell(row, "asset"):
        asset = places.asset(_cell(row, "asset"))
        if asset is None:
            problems.append(f"The equipment '{_cell(row, 'asset')}' is not in this property yet. "
                            "Import the Assets file first, or check the spelling against the app.")
        else:
            values["asset_id"] = asset.id
    if not values.get("asset_id") and not any(values.get(k) for k in ("location_id", "unit_id", "floor_id", "building_id")):
        problems.append("Give the asset or a place (building, floor, unit_number or location).")
    values["property_id"] = property_id
    existing = session.scalar(select(PMSchedule).where(
        PMSchedule.property_id == property_id, func.lower(PMSchedule.name) == name.lower(),
        PMSchedule.asset_id == values.get("asset_id"))) if name and not problems else None
    if existing is not None:
        result.action = "update"
        result.existing_id = existing.id
    result.values = values
    result.problems = problems
    if problems:
        result.action = "error"
    return result


def _check_part(session, property_id, row) -> RowResult:
    problems, values = [], {}
    name = _cell(row, "name")
    item_number = _cell(row, "item_number")
    result = RowResult(line=0, action="create", label=name or item_number)
    if not name:
        problems.append("Name is required.")
    values["name"] = name
    values["item_number"] = item_number or None
    values["description"] = _cell(row, "description") or None
    if _cell(row, "minimum_quantity"):
        try:
            values["minimum_quantity"] = parse_number(_cell(row, "minimum_quantity"))
        except ValueError as e:
            problems.append(f"minimum_quantity: {e}.")
    try:
        values["active"] = parse_yes_no(_cell(row, "active"), default=True)
    except ValueError as e:
        problems.append(f"active: {e}.")
    values["property_id"] = property_id
    existing = None
    if item_number:
        existing = session.scalar(select(InventoryItem).where(
            InventoryItem.property_id == property_id, func.lower(InventoryItem.item_number) == item_number.lower()))
    elif name:
        existing = session.scalar(select(InventoryItem).where(
            InventoryItem.property_id == property_id, func.lower(InventoryItem.name) == name.lower(),
            InventoryItem.item_number.is_(None)))
    if existing is not None and not problems:
        result.action = "update"
        result.existing_id = existing.id
    result.values = values
    result.problems = problems
    if problems:
        result.action = "error"
    return result


# ---- Saving checked rows -------------------------------------------------------------------------

def apply(session, report: Report) -> dict:
    """Saves the checked rows. Refuses to run if the report has any problems."""
    if not report.ok:
        raise ValueError("The file has problems. Fix them and check the file again before importing.")
    counts = {"create": 0, "update": 0}
    for row in report.rows:
        if row.action == "create":
            obj = _new_object(report.kind)
            for key, value in row.values.items():
                if value is not None and value is not CLEAR:
                    setattr(obj, key, value)
            session.add(obj)
            session.flush()
            if report.kind == "vendors":
                prop = session.get(Property, report.property_id)
                if prop is not None and prop not in obj.properties:
                    obj.properties.append(prop)
        elif row.action == "update":
            obj = session.get(_model_for(report.kind), row.existing_id)
            if obj is None:
                continue
            for key, value in row.values.items():
                if key == "property_id":
                    continue
                if value is CLEAR:
                    setattr(obj, key, None)
                elif value is not None:
                    setattr(obj, key, value)
        counts[row.action] += 1
    session.commit()
    return counts


def _model_for(kind: str):
    return {"vendors": Vendor, "assets": Asset, "pm_schedules": PMSchedule, "parts": InventoryItem}[kind]


def _new_object(kind: str):
    if kind == "vendors":
        return Vendor(status="Active")
    if kind == "assets":
        return Asset()
    if kind == "pm_schedules":
        return PMSchedule()
    return InventoryItem(created_at=utcnow())


# ---- Exporting current records (to edit and re-import) -------------------------------------------

def _template_headers(kind: str) -> list[str]:
    return read_rows(template_path(kind).read_bytes(), kind)[0]


def export_table(session, kind: str, property_id: str) -> tuple[list[str], list[list]]:
    """The records in one property, in the same columns as the template, with the record ID first.
    Dates are returned as date objects; the file writers turn them into text."""
    headers = ["id"] + _template_headers(kind)
    rows: list[list] = []
    yes_no = lambda flag: "yes" if flag else "no"  # noqa: E731

    def name_of(model, record_id):
        if not record_id:
            return ""
        obj = session.get(model, record_id)
        return "" if obj is None else (obj.unit_number if model is Unit else obj.name)

    if kind == "vendors":
        vendors = session.scalars(select(Vendor).where(
            Vendor.properties.any(Property.id == property_id)).order_by(Vendor.company_name)).all()
        for v in vendors:
            rows.append([v.id, v.company_name, v.contact_name or "", v.phone or "", v.email or "",
                         v.license_number or "", v.license_expires, v.insurance_expires,
                         yes_no(v.w9_on_file), v.status])
    elif kind == "assets":
        assets = session.scalars(select(Asset).where(Asset.property_id == property_id)
                                 .order_by(Asset.name)).all()
        for a in assets:
            asset_type = session.get(LookupValue, a.asset_type_id)
            parent = session.get(Asset, a.parent_asset_id) if a.parent_asset_id else None
            rows.append([a.id, a.name, asset_type.value if asset_type else "",
                         a.make or "", a.model or "", a.serial_number or "",
                         a.install_date, a.warranty_expires, a.expected_life_years,
                         a.certificate_expires, a.inspection_due,
                         name_of(Building, a.building_id), name_of(Floor, a.floor_id),
                         name_of(Unit, a.unit_id), name_of(Location, a.location_id),
                         parent.name if parent else "", yes_no(a.active)])
    elif kind == "pm_schedules":
        schedules = session.scalars(select(PMSchedule).where(PMSchedule.property_id == property_id)
                                    .order_by(PMSchedule.name)).all()
        for p in schedules:
            asset = session.get(Asset, p.asset_id) if p.asset_id else None
            rows.append([p.id, p.name, p.description or "", asset.name if asset else "",
                         name_of(Location, p.location_id), name_of(Unit, p.unit_id),
                         name_of(Floor, p.floor_id), name_of(Building, p.building_id),
                         p.priority, p.interval_count, p.interval_unit, p.next_due_date,
                         p.season, p.custom_months or "", yes_no(p.active)])
    elif kind == "parts":
        items = session.scalars(select(InventoryItem).where(InventoryItem.property_id == property_id)
                                .order_by(InventoryItem.name)).all()
        for i in items:
            rows.append([i.id, i.name, i.item_number or "", i.description or "",
                         i.minimum_quantity if i.minimum_quantity is not None else "", yes_no(i.active)])
    return headers, rows


def _csv_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, dt.date):
        return value.isoformat()
    return str(value)


def build_csv(headers: list[str], rows: list[list]) -> bytes:
    """A CSV file Excel opens correctly (UTF-8 with a byte-order mark)."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(headers)
    for row in rows:
        writer.writerow([_csv_text(v) for v in row])
    return out.getvalue().encode("utf-8-sig")


def build_xlsx(kind: str, headers: list[str], rows: list[list]) -> bytes:
    """An Excel workbook: a 'Records' sheet to edit, and a 'How to fill this in' sheet."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    sheet = wb.active
    sheet.title = "Records"
    sheet.append(headers)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="4B5721")
    for row in rows:
        sheet.append(list(row))
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, dt.date):
                cell.number_format = "yyyy-mm-dd"
    sheet.freeze_panes = "B2"
    for idx, header in enumerate(headers, start=1):
        width = max([len(header)] + [len(_csv_text(r[idx - 1])) for r in rows if idx - 1 < len(r)])
        sheet.column_dimensions[sheet.cell(row=1, column=idx).column_letter].width = min(max(width + 2, 10), 48)

    guide = wb.create_sheet("How to fill this in")
    guide.append(["Column", "What to put in it", "Example", "Required?"])
    for c in column_help(kind):
        guide.append([c["label"], c["what"], c["example"], "Yes" if c["required"] else "No"])
    guide.append([])
    guide.append(["Tip", "To clear a value on an existing record, type [clear] in that cell. "
                         "A blank cell leaves the value as it is.", "", ""])
    guide.column_dimensions["A"].width = 26
    guide.column_dimensions["B"].width = 70
    guide.column_dimensions["C"].width = 30
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
