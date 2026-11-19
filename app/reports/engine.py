"""The report engine: check a saved report definition, ask its parameters, and run it.

A definition is a plain dictionary (stored as JSON):

    source        work_orders | assets | pm_compliance
    title         text shown above the report
    columns       [{"kind": "field" | "formula", "key": name}]           (up to 30)
    groups        [{"key": name, "desc": bool}]                          (up to 3)
    totals        [{"fn": count | sum | avg | min | max, "of": name}]    (up to 10)
    sort          [{"key": name, "desc": bool}]                          (within the groups)
    filters       [{"key": field, "op": op, "param": name | None, "value": literal}]
    having        [{"total": index, "op": op, "value": number}]          (show only groups where...)
    formulas      [{"name": name, "text": formula}]                      (this report only)
    parameters    [{"name", "label", "type", "required", "default", "ask_every_time", "min", "max",
                    "options", "options_field"}]
    remember_answers   bool  (people's last answers are kept for them)
    chart         {"type": bar | line | pie, "total": index} or None

Names used in columns, groups, totals and formulas are either fields of the source or formulas
(this report's own, or the shared library). The shared library is passed in by the caller.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import time
from dataclasses import dataclass, field

from . import expr
from .sources import SOURCES, available_fields, load_rows

ROW_LIMIT_SCREEN = 20_000
ROW_LIMIT_EXPORT = 100_000
TIME_LIMIT_SECONDS = 20
MAX_COLUMNS = 30
MAX_GROUPS = 3
MAX_TOTALS = 10
MAX_FILTERS = 10
MAX_PARAMETERS = 10
MAX_SORTS = 5
MAX_FORMULAS = 20
TOTAL_FUNCTIONS = ("count", "sum", "avg", "min", "max")
PARAM_TYPES = ("text", "number", "yes_no", "date", "date_range", "pick_one", "pick_many")
PARAM_TYPE_LABELS = {
    "text": "Text", "number": "Number", "yes_no": "Yes or no", "date": "Date",
    "date_range": "Date range", "pick_one": "Pick one from a list", "pick_many": "Pick several from a list",
}
COMPARE_OPS = ("=", "<>", "<", "<=", ">", ">=")
QUICK_RANGES = [
    ("today", "Today"), ("yesterday", "Yesterday"), ("this_week", "This week"),
    ("last_7", "Last 7 days"), ("last_30", "Last 30 days"), ("this_month", "This month"),
    ("last_month", "Last month"), ("this_quarter", "This quarter"), ("this_year", "This year"),
    ("last_year", "Last year"), ("custom", "Custom dates"),
]
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class ReportTimeout(Exception):
    """The report ran past its time limit."""


class ReportTooLarge(Exception):
    """The report has more rows than the limit for this use."""

    def __init__(self, count: int, limit: int):
        super().__init__(f"{count} rows")
        self.count = count
        self.limit = limit


@dataclass
class Result:
    title: str
    source_label: str
    columns: list[str]
    lines: list[dict]
    grand: list[dict]
    row_count: int
    chart: dict | None
    warnings: list[str] = field(default_factory=list)
    answers_text: list[str] = field(default_factory=list)


def blank_definition(source: str = "work_orders") -> dict:
    return {
        "source": source, "title": "", "columns": [], "groups": [], "totals": [], "sort": [],
        "filters": [], "having": [], "formulas": [], "parameters": [], "remember_answers": True,
        "chart": None,
    }


# ---- Checking a definition ------------------------------------------------------------------------

def validate(definition: dict, user, library: dict[str, str]) -> tuple[dict, list[str]]:
    """A cleaned copy of the definition, and the plain-language problems with it (empty if none)."""
    errors: list[str] = []
    d = blank_definition()
    source = definition.get("source")
    if source not in SOURCES:
        return d, ["Choose a data source: work orders, assets or PM compliance."]
    d["source"] = source
    d["title"] = str(definition.get("title") or "").strip()[:120]
    d["remember_answers"] = bool(definition.get("remember_answers", True))
    allowed, hidden = available_fields(source, user)
    field_kinds = {k: f.kind for k, f in allowed.items()}

    # This report's own formulas.
    formulas_in = definition.get("formulas") or []
    if len(formulas_in) > MAX_FORMULAS:
        errors.append(f"A report can have up to {MAX_FORMULAS} formulas of its own.")
    own: dict[str, str] = {}
    for item in formulas_in[:MAX_FORMULAS]:
        name = str(item.get("name") or "").strip()
        text = str(item.get("text") or "").strip()
        if not _NAME_RE.match(name):
            errors.append(f"Formula name '{name}' must start with a letter and use only letters, numbers and underscores.")
            continue
        if name in allowed or name in hidden:
            errors.append(f"'{name}' is the name of a field. Choose another name for the formula.")
            continue
        own[name] = text
        d["formulas"].append({"name": name, "text": text})

    texts = {**library, **own}  # this report's formulas take the place of library ones with the same name
    formula_asts: dict[str, object] = {}
    for name, text in texts.items():
        try:
            formula_asts[name] = expr.parse(text)
        except expr.FormulaError as err:
            if name in own:
                errors.append(f"Formula '{name}': {err.message}")
    for name in own:
        if name in formula_asts:
            problems = expr.check_syntax(formula_asts[name], set(allowed), hidden, set(texts))
            errors.extend(f"Formula '{name}': {p}" for p in problems)
    # Shared formulas must not loop back on themselves (only the ones this report uses matter).
    graph = expr.formula_names(texts)
    cycle = expr.find_cycle(graph)
    if cycle:
        errors.append("These formulas refer to each other in a loop: " + " → ".join(cycle) + ". Remove one of the links.")

    formula_names = set(texts)

    def known(name: str) -> bool:
        return name in allowed or name in formula_names

    def name_error(name: str, where: str) -> str | None:
        if name in hidden:
            return f"'{name}' is not available to your account ({where})."
        if not known(name):
            close = difflib.get_close_matches(name, sorted(set(allowed) | formula_names), n=1)
            hint = f" Did you mean '{close[0]}'?" if close else ""
            return f"'{name}' is not a field or formula ({where}).{hint}"
        return None

    # Columns.
    cols = definition.get("columns") or []
    if len(cols) > MAX_COLUMNS:
        errors.append(f"A report can show up to {MAX_COLUMNS} columns.")
    for item in cols[:MAX_COLUMNS]:
        key = str(item.get("key") or "")
        err = name_error(key, "column")
        if err:
            errors.append(err)
        else:
            d["columns"].append({"kind": "formula" if key in formula_names and key not in allowed else "field", "key": key})

    # Groups.
    groups = definition.get("groups") or []
    if len(groups) > MAX_GROUPS:
        errors.append(f"A report can group up to {MAX_GROUPS} levels.")
    for item in groups[:MAX_GROUPS]:
        key = str(item.get("key") or "")
        err = name_error(key, "group")
        if err:
            errors.append(err)
        else:
            d["groups"].append({"key": key, "desc": bool(item.get("desc"))})

    # Totals.
    totals = definition.get("totals") or []
    if len(totals) > MAX_TOTALS:
        errors.append(f"A report can have up to {MAX_TOTALS} totals.")
    for item in totals[:MAX_TOTALS]:
        fn = item.get("fn")
        of = str(item.get("of") or "")
        if fn not in TOTAL_FUNCTIONS:
            errors.append("Each total must be count, sum, average, minimum or maximum.")
            continue
        if fn == "count":
            d["totals"].append({"fn": "count", "of": ""})
            continue
        err = name_error(of, "total")
        if err:
            errors.append(err)
        elif fn in ("sum", "avg") and field_kinds.get(of) in ("text", "date", "yes_no"):
            errors.append(f"A {fn} needs a number, and '{allowed[of].label}' is not a number.")
        else:
            d["totals"].append({"fn": fn, "of": of})

    # Sorting within the groups.
    for item in (definition.get("sort") or [])[:MAX_SORTS]:
        key = str(item.get("key") or "")
        err = name_error(key, "sort")
        if err:
            errors.append(err)
        else:
            d["sort"].append({"key": key, "desc": bool(item.get("desc"))})

    # Parameters (asked when the report runs).
    params_in = definition.get("parameters") or []
    if len(params_in) > MAX_PARAMETERS:
        errors.append(f"A report can ask up to {MAX_PARAMETERS} questions.")
    seen = set()
    for item in params_in[:MAX_PARAMETERS]:
        name = str(item.get("name") or "").strip()
        ptype = item.get("type")
        label = str(item.get("label") or "").strip() or name
        if not _NAME_RE.match(name) or name in seen:
            errors.append(f"Question name '{name}' must be unique, and use lower case letters, numbers and underscores.")
            continue
        seen.add(name)
        if ptype not in PARAM_TYPES:
            errors.append(f"Question '{label}' needs a type: {', '.join(PARAM_TYPE_LABELS.values())}.")
            continue
        p = {"name": name, "label": label[:80], "type": ptype, "required": bool(item.get("required")),
             "ask_every_time": bool(item.get("ask_every_time")), "default": item.get("default"),
             "min": item.get("min"), "max": item.get("max"), "options": [], "options_field": None}
        if ptype in ("pick_one", "pick_many"):
            opts = item.get("options_field")
            if opts:
                if opts not in allowed:
                    errors.append(f"Question '{label}': the list field '{opts}' is not available to your account.")
                    continue
                p["options_field"] = opts
            else:
                p["options"] = [str(o).strip() for o in (item.get("options") or []) if str(o).strip()][:200]
                if not p["options"]:
                    errors.append(f"Question '{label}' needs a list of choices, or a field to take them from.")
                    continue
        d["parameters"].append(p)
    param_types = {p["name"]: p["type"] for p in d["parameters"]}

    # Filters.
    for item in (definition.get("filters") or [])[:MAX_FILTERS]:
        key = str(item.get("key") or "")
        if key not in allowed:
            errors.append(f"Filter: '{key}' is not a field you can filter by." if key not in hidden
                          else f"Filter: '{key}' is not available to your account.")
            continue
        kind = allowed[key].kind
        op = item.get("op")
        param = item.get("param") or None
        if param:
            if param not in param_types:
                errors.append(f"Filter on '{allowed[key].label}' uses a question '{param}' that does not exist.")
                continue
            ptype = param_types[param]
            # The question's type decides how the answer is compared.
            fixed = {"date_range": "between", "yes_no": "=", "pick_many": "in", "pick_one": "="}
            if ptype in fixed:
                op = fixed[ptype]
            elif ptype == "text":
                op = "contains"
            else:  # number or date
                op = op if op in COMPARE_OPS else "="
            d["filters"].append({"key": key, "op": op, "param": param, "value": None})
            continue
        allowed_ops = _ops_for_kind(kind)
        if op not in allowed_ops:
            errors.append(f"Filter on '{allowed[key].label}': choose one of {', '.join(allowed_ops)}.")
            continue
        d["filters"].append({"key": key, "op": op, "param": None, "value": item.get("value")})

    # Show only groups where ...
    for item in (definition.get("having") or [])[:MAX_FILTERS]:
        index = item.get("total")
        op = item.get("op")
        if not isinstance(index, int) or not (0 <= index < len(d["totals"])):
            errors.append("'Show only groups where' must refer to a total that is in the report.")
            continue
        if op not in COMPARE_OPS:
            errors.append("'Show only groups where' needs a comparison such as is greater than.")
            continue
        try:
            value = float(item.get("value"))
        except (TypeError, ValueError):
            errors.append("'Show only groups where' needs a number to compare with.")
            continue
        d["having"].append({"total": index, "op": op, "value": value})

    chart = definition.get("chart")
    if chart:
        if chart.get("type") not in ("bar", "line", "pie"):
            errors.append("The chart must be a bar, line or pie chart.")
        elif not d["groups"]:
            errors.append("A chart needs at least one group, so it has something to count by.")
        elif not isinstance(chart.get("total"), int) or not (0 <= chart["total"] < len(d["totals"])):
            errors.append("The chart needs a total from this report to show.")
        else:
            d["chart"] = {"type": chart["type"], "total": chart["total"]}

    if not d["columns"] and not d["totals"]:
        errors.append("Add at least one column or total.")
    return d, errors


def _ops_for_kind(kind: str) -> tuple[str, ...]:
    if kind == "yes_no":
        return ("=",)
    if kind == "text":
        return ("=", "<>", "contains")
    return COMPARE_OPS


# ---- Parameters ---------------------------------------------------------------------------------

def quick_bounds(quick: str, today: dt.date) -> tuple[dt.date, dt.date] | None:
    """The start and end dates for a quick choice, from the day the report runs."""
    if quick == "today":
        return today, today
    if quick == "yesterday":
        y = today - dt.timedelta(days=1)
        return y, y
    if quick == "this_week":
        start = today - dt.timedelta(days=today.weekday())
        return start, start + dt.timedelta(days=6)
    if quick == "last_7":
        return today - dt.timedelta(days=6), today
    if quick == "last_30":
        return today - dt.timedelta(days=29), today
    if quick == "this_month":
        start = today.replace(day=1)
        return start, _month_end(start)
    if quick == "last_month":
        start = (today.replace(day=1) - dt.timedelta(days=1)).replace(day=1)
        return start, _month_end(start)
    if quick == "this_quarter":
        first_month = 3 * ((today.month - 1) // 3) + 1
        start = today.replace(month=first_month, day=1)
        end_month = first_month + 2
        end = _month_end(today.replace(month=end_month, day=1))
        return start, end
    if quick == "this_year":
        return today.replace(month=1, day=1), today.replace(month=12, day=31)
    if quick == "last_year":
        y = today.year - 1
        return dt.date(y, 1, 1), dt.date(y, 12, 31)
    return None


def _month_end(first: dt.date) -> dt.date:
    return (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)


def resolve_parameters(parameters: list[dict], answers: dict, today: dt.date) -> tuple[dict, list[str]]:
    """The value of each question, from the answers given. Returns (values, problems)."""
    values: dict = {}
    problems: list[str] = []
    for p in parameters:
        raw = answers.get(p["name"]) or {}
        label = p["label"]
        ptype = p["type"]
        value = None
        try:
            if ptype == "text":
                text = str(raw.get("value") or "").strip()
                value = text or None
            elif ptype == "number":
                text = str(raw.get("value") or "").strip()
                if text:
                    value = float(text)
                    if p.get("min") not in (None, "") and value < float(p["min"]):
                        problems.append(f"'{label}' must be at least {p['min']}.")
                    if p.get("max") not in (None, "") and value > float(p["max"]):
                        problems.append(f"'{label}' must be no more than {p['max']}.")
            elif ptype == "yes_no":
                value = raw.get("value") in (True, "yes", "on", "true", "1")
                if raw.get("value") in (None, ""):
                    value = None
            elif ptype == "date":
                text = str(raw.get("value") or "").strip()
                value = dt.date.fromisoformat(text) if text else None
            elif ptype == "date_range":
                quick = raw.get("quick") or ""
                if quick and quick != "custom":
                    value = quick_bounds(quick, today)
                else:
                    start_text = str(raw.get("start") or "").strip()
                    end_text = str(raw.get("end") or "").strip()
                    if start_text or end_text:
                        start = dt.date.fromisoformat(start_text) if start_text else dt.date(1900, 1, 1)
                        end = dt.date.fromisoformat(end_text) if end_text else dt.date(2999, 12, 31)
                        if end < start:
                            problems.append(f"'{label}': the end date is before the start date.")
                        value = (start, end)
            elif ptype == "pick_one":
                text = str(raw.get("value") or "").strip()
                value = text or None
            elif ptype == "pick_many":
                chosen = [str(v).strip() for v in (raw.get("values") or []) if str(v).strip()]
                value = chosen or None
        except ValueError:
            problems.append(f"'{label}' is not a valid {'date' if 'date' in ptype else 'number'}.")
            value = None
        if p.get("required") and value in (None, "", []):
            problems.append(f"'{label}' is required.")
        values[p["name"]] = value
    return values, problems


def describe_answers(parameters: list[dict], values: dict) -> list[str]:
    out = []
    for p in parameters:
        v = values.get(p["name"])
        if v in (None, "", []):
            continue
        if isinstance(v, tuple):
            text = f"{format_value(v[0])} to {format_value(v[1])}"
        elif isinstance(v, list):
            text = ", ".join(v)
        elif isinstance(v, bool):
            text = "Yes" if v else "No"
        else:
            text = str(format_value(v))
        out.append(f"{p['label']}: {text}")
    return out


# ---- Matching rows to filters ---------------------------------------------------------------------

def _normal(v):
    if isinstance(v, str):
        return v.lower()
    if isinstance(v, dt.datetime):
        return v.date()
    return v


def _match(value, op: str, operand) -> bool:
    if value is None:
        return False
    if op == "between":
        lo, hi = operand
        v = _normal(value)
        try:
            return lo <= v <= hi
        except TypeError:
            return False
    if op == "in":
        return _normal(value) in {str(o).lower() for o in operand}
    if op == "contains":
        return str(operand).lower() in str(value).lower()
    if operand is None:
        return False
    a, b = _normal(value), _normal(operand)
    try:
        return {"=": a == b, "<>": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    except TypeError:
        return False


def _filter_operand(f: dict, values: dict, kind: str):
    """What a filter compares with. None means no restriction (an unanswered question, or a blank value)."""
    if f["param"]:
        v = values.get(f["param"])
        if v is None:
            return None
        if f["op"] == "between":
            return v if isinstance(v, tuple) else None
        if f["op"] == "in":
            return v if isinstance(v, list) else [v]
        return v
    value = f["value"]
    if value in (None, ""):
        return None
    if kind == "date" and isinstance(value, str):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            return None
    if kind == "number" and isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return value


# ---- Formatting -----------------------------------------------------------------------------------

def format_value(v) -> str | float | int:
    """A value as it is shown and exported: dates as 'Nov 19, 2026', yes or no, numbers to two places."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, dt.datetime):
        v = v.date()
    if isinstance(v, dt.date):
        return f"{v:%b} {v.day}, {v.year}"
    if isinstance(v, float):
        return round(v, 2)
    return v


def distinct_values(session, user, source: str, key: str, today: dt.date) -> list[str]:
    """The different values a field has in the rows the person can see, for a pick list."""
    values = {str(r.get(key)) for r in load_rows(session, user, source, today) if r.get(key) not in (None, "")}
    return sorted(values, key=str.lower)[:500]


# ---- Running --------------------------------------------------------------------------------------

def run(session, user, definition: dict, library: dict[str, str], values: dict, today: dt.date,
        row_limit: int = ROW_LIMIT_SCREEN, time_limit: float = TIME_LIMIT_SECONDS) -> Result:
    """Run a checked definition. Raises ReportTimeout or ReportTooLarge with a plain message to show."""
    started = time.monotonic()

    def check_time():
        if time.monotonic() - started > time_limit:
            raise ReportTimeout("This report took longer than 20 seconds. Narrow the filters and run it again.")

    source = definition["source"]
    allowed, _ = available_fields(source, user)
    rows = load_rows(session, user, source, today)
    check_time()
    filters = []
    for f in definition["filters"]:
        operand = _filter_operand(f, values, allowed[f["key"]].kind)
        if operand is not None:  # no answer means no restriction
            filters.append((f["key"], f["op"], operand))
    kept = []
    for n, row in enumerate(rows):
        if n % 2000 == 0:
            check_time()
        if all(_match(row.get(key), op, operand) for key, op, operand in filters):
            kept.append(row)
    if len(kept) > row_limit:
        raise ReportTooLarge(len(kept), row_limit)

    all_formulas = {**library, **{f["name"]: f["text"] for f in definition["formulas"]}}
    asts = {}
    for name, text in all_formulas.items():
        try:
            asts[name] = expr.parse(text)
        except expr.FormulaError:
            pass
    needed = {c["key"] for c in definition["columns"] if c["kind"] == "formula"}
    needed |= {g["key"] for g in definition["groups"]} | {s["key"] for s in definition["sort"]}
    needed |= {t["of"] for t in definition["totals"] if t["of"]}
    needed = {n for n in needed if n in asts}
    warnings: list[str] = []
    blank_count = 0
    for n, row in enumerate(kept):
        if n % 2000 == 0:
            check_time()
        for name in needed:
            try:
                row[name] = expr.evaluate(asts[name], row, asts)
            except expr.FormulaError as err:
                row[name] = None
                blank_count += 1
                if len(warnings) < 3:
                    warnings.append(f"Formula '{name}' could not be worked out for some rows: {err.message}")
    if blank_count and not warnings:
        warnings.append(f"{blank_count} value(s) were left blank because a formula could not be worked out.")

    columns = [_label_for(c["key"], source, definition) for c in definition["columns"]]

    # Sorting: detail sorts first (least important), then the groups (most important). Stable sorts.
    for s in reversed(definition["sort"]):
        kept.sort(key=_sort_key(s["key"], s["desc"]), reverse=s["desc"])
    for g in reversed(definition["groups"]):
        kept.sort(key=_sort_key(g["key"], g["desc"]), reverse=g["desc"])

    # Grand totals include every row, even those in groups hidden by "show only groups where".
    grand_values = _totals_for(kept, definition["totals"])
    grand = [{"label": _total_label(t, source, definition), "value": format_value(v)}
             for t, v in zip(definition["totals"], grand_values)]

    lines: list[dict] = []
    top_nodes = []
    if definition["groups"]:
        tree = _group(kept, definition["groups"], 0)
        _attach_totals(tree, definition["totals"], check_time)
        top_nodes = _visible_nodes(tree, definition["having"])
        _emit(top_nodes, 0, definition, lines, source, check_time)
    else:
        for row in kept:
            lines.append({"kind": "detail", "level": 0,
                          "cells": [format_value(_cell(row, c)) for c in definition["columns"]]})
    chart = None
    if definition["chart"]:
        index = definition["chart"]["total"]
        chart = {
            "type": definition["chart"]["type"],
            "labels": [_group_label(n, definition["groups"][0]) for n in top_nodes],
            "values": [n["totals"][index] if n["totals"][index] is not None else 0 for n in top_nodes],
            "name": _total_label(definition["totals"][index], source, definition),
        }
    return Result(
        title=definition.get("title") or SOURCES[source]["label"],
        source_label=SOURCES[source]["label"],
        columns=columns,
        lines=lines,
        grand=grand,
        row_count=len(kept),
        chart=chart,
        warnings=warnings,
    )


def _cell(row: dict, column: dict):
    return row.get(column["key"])


def _label_for(key: str, source: str, definition: dict) -> str:
    fields = {f.key: f.label for f in SOURCES[source]["fields"]}
    return fields.get(key, key.replace("_", " ").capitalize())


def _total_label(total: dict, source: str, definition: dict) -> str:
    if total["fn"] == "count":
        return "Count"
    word = {"sum": "Total", "avg": "Average", "min": "Lowest", "max": "Highest"}[total["fn"]]
    return f"{word} of {_label_for(total['of'], source, definition)}"


def _sort_key(key: str, desc: bool):
    def k(row):
        v = _normal(row.get(key))
        if desc:
            return (v is not None, v if v is not None else 0)
        return (v is None, v if v is not None else 0)
    return k


def _group(rows: list[dict], groups: list[dict], level: int) -> list[dict] | dict:
    if level == len(groups):
        return {"rows": rows}
    key = groups[level]["key"]
    nodes = []
    current = None
    bucket: list[dict] = []
    for row in rows:
        v = _normal(row.get(key))
        if current is None or v != current["value"] or (current["value"] is None) != (v is None):
            if current is not None:
                current["rows"] = bucket
                nodes.append(current)
            current = {"value": v, "raw": row.get(key)}
            bucket = []
        bucket.append(row)
    if current is not None:
        current["rows"] = bucket
        nodes.append(current)
    for node in nodes:
        node["children"] = _group(node["rows"], groups, level + 1)
    return nodes


def _attach_totals(tree, totals: list[dict], check_time):
    if isinstance(tree, dict):
        return
    for node in tree:
        check_time()
        node["totals"] = _totals_for(node["rows"], totals)
        _attach_totals(node["children"], totals, check_time)


def _totals_for(rows: list[dict], totals: list[dict]) -> list:
    out = []
    for t in totals:
        if t["fn"] == "count":
            out.append(len(rows))
            continue
        nums = [r.get(t["of"]) for r in rows if r.get(t["of"]) is not None]
        nums = [n for n in nums if isinstance(n, (int, float)) and not isinstance(n, bool)]
        if not nums:
            out.append(None)
        elif t["fn"] == "sum":
            out.append(round(sum(nums), 2))
        elif t["fn"] == "avg":
            out.append(round(sum(nums) / len(nums), 2))
        elif t["fn"] == "min":
            out.append(min(nums))
        else:
            out.append(max(nums))
    return out


def _visible_nodes(nodes, having: list[dict]):
    keep = []
    for node in nodes:
        if all(_compare_num(node["totals"][h["total"]], h["op"], h["value"]) for h in having):
            node["children"] = node["children"] if isinstance(node["children"], dict) else _visible_nodes(node["children"], having)
            keep.append(node)
    return keep


def _compare_num(v, op, target) -> bool:
    if v is None:
        return False
    return {"=": v == target, "<>": v != target, "<": v < target, "<=": v <= target,
            ">": v > target, ">=": v >= target}[op]


def _group_label(node: dict, group: dict) -> str:
    if node["value"] is None:
        return "(blank)"
    return str(format_value(node["raw"]))


def _emit(nodes, level, definition, lines, source, check_time):
    groups = definition["groups"]
    for node in nodes:
        check_time()
        label = _group_label(node, groups[level])
        lines.append({"kind": "header", "level": level, "label": f"{_label_for(groups[level]['key'], source, definition)}: {label}",
                      "cells": []})
        if level + 1 < len(groups):
            _emit(node["children"], level + 1, definition, lines, source, check_time)
        else:
            for row in node["rows"]:
                lines.append({"kind": "detail", "level": level + 1,
                              "cells": [format_value(_cell(row, c)) for c in definition["columns"]]})
        lines.append({"kind": "footer", "level": level, "label": f"Total for {label}",
                      "totals": [{"label": _total_label(t, source, definition), "value": format_value(v)}
                                 for t, v in zip(definition["totals"], node["totals"])]})
