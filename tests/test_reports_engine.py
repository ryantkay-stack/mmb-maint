"""Report builder, Release A: the formula language, the checks on a saved report, and running it."""
import datetime as dt

import pytest

from app.models import Property, WorkOrder
from app.reports import engine as E
from app.reports import expr
from app.reports.sources import available_fields, load_rows

TODAY = dt.date(2026, 10, 19)


def ev(text, values=None, formulas=None):
    return expr.evaluate(expr.parse(text), values or {}, formulas or {})


# ---- The formula language -----------------------------------------------------------------------

def test_arithmetic_and_precedence():
    assert ev("2 + 3 * 4") == 14
    assert ev("(2 + 3) * 4") == 20
    assert ev("-3 + 5") == 2
    assert ev("10 / 4") == 2.5


def test_dates_subtract_to_days_and_add_days():
    a, b = dt.date(2026, 1, 1), dt.date(2026, 1, 11)
    assert ev("b - a", {"a": a, "b": b}) == 10
    assert ev("add_days(a, 30)", {"a": a}) == dt.date(2026, 1, 31)
    assert ev("days_between(a, b)", {"a": a, "b": b}) == 10


def test_text_comparisons_ignore_case_and_if_picks_a_branch():
    values = {"status": "Completed", "completed": dt.date(2026, 3, 2), "due": dt.date(2026, 3, 1)}
    assert ev('if(status = "completed" and completed <= due, 1, 0)', values) == 0
    assert ev('if(completed <= add_days(due, 3), "On time", "Late")', values) == "On time"


def test_division_by_zero_is_blank_and_guarded_by_if():
    assert ev("a / 0", {"a": 4}) is None
    assert ev("if(n > 0, total / n, 0)", {"n": 0, "total": 9}) == 0


def test_blank_values_make_arithmetic_blank():
    assert ev("a + 1", {"a": None}) is None
    assert ev("coalesce(a, 7) + 1", {"a": None}) == 8


def test_text_functions():
    assert ev('upper("ok")') == "OK"
    assert ev('left("Riverside", 4)') == "Rive"
    assert ev('right("Riverside", 4)') == "side"
    assert ev('contains("Hallway HVAC", "hvac")') is True
    assert ev("text(12)") == "12"


def test_a_named_formula_can_use_another_formula():
    formulas = {"a": expr.parse("base * 2"), "b": expr.parse("a + 1")}
    assert ev("b", {"base": 5}, formulas) == 11


def test_a_formula_that_refers_to_itself_is_stopped():
    formulas = {"a": expr.parse("b + 1"), "b": expr.parse("a + 1")}
    with pytest.raises(expr.FormulaError, match="refers to itself"):
        ev("a", {}, formulas)


def test_circular_references_are_found_before_saving():
    graph = expr.formula_names({"a": "b + 1", "b": "a * 2", "c": "1"})
    cycle = expr.find_cycle(graph)
    assert cycle and "a" in cycle and "b" in cycle


@pytest.mark.parametrize("text, message", [
    ('status = "Completed', "missing its closing quote"),
    ("(1 + 2", "ends too soon"),
    ("1 + 2)", "closing bracket"),
    ("", "empty"),
    ("1 $ 2", "not allowed in a formula"),
    ("and", "wrong place"),
])
def test_bad_formulas_get_plain_messages(text, message):
    with pytest.raises(expr.FormulaError, match=message):
        expr.parse(text)


def test_length_limit_is_enforced():
    with pytest.raises(expr.FormulaError, match="limit is 500"):
        expr.parse("1+" * 300 + "1")


def test_deep_nesting_is_refused_without_crashing():
    with pytest.raises(expr.FormulaError, match="nested too deeply"):
        expr.parse("(" * 100 + "1" + ")" * 100)


@pytest.mark.parametrize("text", [
    "__import__('os').system('ls')", "open('/etc/passwd')", "eval('1')", "a.b", "[1, 2]", "lambda x: x",
])
def test_code_like_text_is_never_run(text):
    try:
        tree = expr.parse(text)
    except expr.FormulaError:
        return  # refused as a formula: fine
    problems = expr.check_syntax(tree, {"a"})
    assert problems, f"{text!r} should not pass the check"


def test_unknown_names_suggest_the_closest_field():
    problems = expr.check_syntax(expr.parse("due_dt + 1"), {"due_date", "status"})
    assert problems and "Did you mean 'due_date'" in problems[0]


def test_hidden_fields_say_they_are_not_available():
    problems = expr.check_syntax(expr.parse("total_cost * 2"), {"status"}, hidden_names={"total_cost"})
    assert problems == ["'total_cost' is not available to your account."]


def test_wrong_number_of_arguments_is_explained():
    problems = expr.check_syntax(expr.parse("days_between(a)"), {"a"})
    assert problems and "needs 2 value(s) and was given 1" in problems[0]


# ---- Checking a saved report ----------------------------------------------------------------------

@pytest.fixture
def orders(db, people):
    """Four work orders with known states: open and due in the past, open, completed on time, completed late."""
    from app.models import Unit
    from tests.test_core import make_wo
    unit = db.query(Unit).order_by(Unit.unit_number).first()
    created = []
    specs = [
        ("Open and overdue", dt.date(2026, 9, 1), None, None),
        ("Open, not due", dt.date(2026, 12, 1), None, None),
        ("Done on time", dt.date(2026, 9, 10), dt.datetime(2026, 9, 5, 12), "Completed"),
        ("Done late", dt.date(2026, 9, 10), dt.datetime(2026, 9, 20, 12), "Completed"),
    ]
    for title, due, done_at, status in specs:
        wo = make_wo(db, people["manager"], unit, title=title, due_date=due)
        wo.status = status or "Open"
        wo.completed_at = done_at
        created.append(wo)
    db.commit()
    return created


@pytest.fixture
def manager(people):
    return people["manager"]


@pytest.fixture
def viewer(people):
    return people["viewer"]


def _clean(definition, user, library=None):
    return E.validate(definition, user, library or {})


def test_a_simple_grouped_report_checks_clean(manager):
    d = E.blank_definition()
    d.update({"title": "By property",
              "columns": [{"kind": "field", "key": "number"}, {"kind": "field", "key": "status"}],
              "groups": [{"key": "property", "desc": False}],
              "totals": [{"fn": "count", "of": ""}]})
    clean, errors = _clean(d, manager)
    assert errors == []
    assert clean["groups"][0]["key"] == "property"


def test_cost_fields_are_refused_for_viewers_but_allowed_for_managers(manager, viewer):
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "total_cost"}]})
    _, errors = _clean(d, viewer)
    assert any("not available to your account" in e for e in errors)
    _, errors = _clean(d, manager)
    assert errors == []


def test_more_than_three_group_levels_is_refused(manager):
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}],
              "groups": [{"key": "property"}, {"key": "status"}, {"key": "priority"}, {"key": "unit"}]})
    _, errors = _clean(d, manager)
    assert any("up to 3 levels" in e for e in errors)


def test_a_report_formula_can_use_a_library_formula(manager):
    library = {"on_time": 'if(is_on_time = true, 1, 0)'}
    d = E.blank_definition()
    d.update({"columns": [{"kind": "formula", "key": "on_time"}],
              "totals": [{"fn": "sum", "of": "on_time"}]})
    clean, errors = _clean(d, manager, library)
    assert errors == []
    assert clean["columns"][0]["kind"] == "formula"


def test_a_loop_between_library_formulas_is_reported(manager):
    library = {"a": "b + 1", "b": "a + 1"}
    d = E.blank_definition()
    d.update({"columns": [{"kind": "formula", "key": "a"}]})
    _, errors = _clean(d, manager, library)
    assert any("refer to each other in a loop" in e for e in errors)


def test_a_formula_named_like_a_field_is_refused(manager):
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}],
              "formulas": [{"name": "number", "text": "1"}]})
    _, errors = _clean(d, manager)
    assert any("name of a field" in e for e in errors)


def test_a_chart_needs_a_group_and_a_total(manager):
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}],
              "totals": [{"fn": "count", "of": ""}],
              "chart": {"type": "bar", "total": 0}})
    _, errors = _clean(d, manager)
    assert any("at least one group" in e for e in errors)


def test_a_filter_on_a_question_uses_the_question_type(manager):
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}],
              "parameters": [{"name": "window", "label": "Opened", "type": "date_range"}],
              "filters": [{"key": "opened_date", "op": "=", "param": "window"}]})
    clean, errors = _clean(d, manager)
    assert errors == []
    assert clean["filters"][0]["op"] == "between"


# ---- Questions asked before a report runs ---------------------------------------------------------

def test_quick_date_choices_follow_the_day_the_report_runs():
    assert E.quick_bounds("last_30", dt.date(2026, 3, 10)) == (dt.date(2026, 2, 9), dt.date(2026, 3, 10))
    assert E.quick_bounds("last_month", dt.date(2026, 3, 15)) == (dt.date(2026, 2, 1), dt.date(2026, 2, 28))
    assert E.quick_bounds("last_month", dt.date(2028, 3, 1)) == (dt.date(2028, 2, 1), dt.date(2028, 2, 29))
    assert E.quick_bounds("this_quarter", dt.date(2026, 2, 10)) == (dt.date(2026, 1, 1), dt.date(2026, 3, 31))
    assert E.quick_bounds("last_year", dt.date(2026, 1, 1)) == (dt.date(2025, 1, 1), dt.date(2025, 12, 31))


def test_required_questions_block_the_run():
    params = [{"name": "site", "label": "Property", "type": "text", "required": True}]
    _, problems = E.resolve_parameters(params, {}, TODAY)
    assert problems == ["'Property' is required."]


def test_end_before_start_is_caught():
    params = [{"name": "w", "label": "Opened", "type": "date_range", "required": False}]
    _, problems = E.resolve_parameters(
        params, {"w": {"quick": "custom", "start": "2026-05-01", "end": "2026-04-01"}}, TODAY)
    assert problems and "end date is before the start date" in problems[0]


def test_bad_dates_and_numbers_are_caught_not_crashed():
    params = [{"name": "d", "label": "Day", "type": "date"}, {"name": "n", "label": "Count", "type": "number",
                                                              "min": 1, "max": 5}]
    _, problems = E.resolve_parameters(params, {"d": {"value": "31st June"}, "n": {"value": "9"}}, TODAY)
    assert any("not a valid date" in p for p in problems)
    assert any("no more than 5" in p for p in problems)


def test_sql_like_text_is_only_a_value_never_code(manager, db, orders):
    params = [{"name": "who", "label": "Vendor", "type": "text", "required": False}]
    values, problems = E.resolve_parameters(params, {"who": {"value": "' OR 1=1 --"}}, TODAY)
    assert problems == [] and values["who"] == "' OR 1=1 --"
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}], "parameters": params,
              "filters": [{"key": "title", "op": "contains", "param": "who"}]})
    clean, errors = _clean(d, manager)
    assert errors == []
    result = E.run(db, manager, clean, {}, values, TODAY)
    assert result.row_count == 0


# ---- Running a report ---------------------------------------------------------------------------

def _run(db, user, definition, library=None, values=None, **kw):
    clean, errors = E.validate(definition, user, library or {})
    assert errors == [], errors
    return E.run(db, user, clean, library or {}, values or {}, TODAY, **kw)


def test_counts_by_property_match_the_database(db, manager, orders):
    d = E.blank_definition()
    d.update({"title": "Count by property", "columns": [{"kind": "field", "key": "number"}],
              "groups": [{"key": "property"}], "totals": [{"fn": "count", "of": ""}]})
    result = _run(db, manager, d)
    headers = [line for line in result.lines if line["kind"] == "header" and line["level"] == 0]
    assert len(headers) >= 1
    assert result.row_count == len(orders) == db.query(WorkOrder).count()
    assert result.grand[0]["value"] == result.row_count


def test_group_totals_add_up_to_the_grand_total(db, manager, orders):
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}], "groups": [{"key": "status"}],
              "totals": [{"fn": "count", "of": ""}]})
    result = _run(db, manager, d)
    footers = [line for line in result.lines if line["kind"] == "footer" and line["level"] == 0]
    assert sum(f["totals"][0]["value"] for f in footers) == result.grand[0]["value"]


def test_show_only_groups_where_hides_groups_but_not_grand_totals(db, manager, orders):
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}], "groups": [{"key": "status"}],
              "totals": [{"fn": "count", "of": ""}],
              "having": [{"total": 0, "op": ">", "value": 10**9}]})
    result = _run(db, manager, d)
    assert not [line for line in result.lines if line["kind"] == "header"]
    assert result.grand[0]["value"] == result.row_count


def test_the_row_limit_stops_a_large_report(db, manager, orders):
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}]})
    with pytest.raises(E.ReportTooLarge):
        _run(db, manager, d, row_limit=0)


def test_the_time_limit_stops_a_slow_report(db, manager, orders):
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}], "groups": [{"key": "status"}]})
    with pytest.raises(E.ReportTimeout, match="20 seconds"):
        _run(db, manager, d, time_limit=-1)


def test_viewers_only_see_their_properties_in_a_report(db, viewer, orders):
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}, {"kind": "field", "key": "property"}]})
    result = _run(db, viewer, d)
    allowed = {p.name for p in db.query(Property).all()}
    properties = {line["cells"][1] for line in result.lines if line["kind"] == "detail"}
    assert properties <= allowed


def test_a_date_range_filter_limits_rows(db, manager, orders):
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}],
              "parameters": [{"name": "w", "label": "Opened", "type": "date_range"}],
              "filters": [{"key": "opened_date", "op": "=", "param": "w"}]})
    everything = _run(db, manager, {**d, "filters": []})
    none = _run(db, manager, d, values={"w": (dt.date(1990, 1, 1), dt.date(1990, 1, 2))})
    assert none.row_count == 0 and everything.row_count >= none.row_count


def test_formula_columns_are_worked_out_for_each_row(db, manager, orders):
    library = {"open_days": "days_open * 1"}
    d = E.blank_definition()
    d.update({"columns": [{"kind": "field", "key": "number"}, {"kind": "formula", "key": "open_days"}],
              "totals": [{"fn": "sum", "of": "open_days"}]})
    result = _run(db, manager, d, library=library)
    assert result.grand[0]["value"] is not None
    assert all(len(line["cells"]) == 2 for line in result.lines if line["kind"] == "detail")


def test_asset_and_pm_sources_load_every_field(db, manager):
    for source in ("assets", "pm_compliance"):
        rows = load_rows(db, manager, source, TODAY)
        allowed, _ = available_fields(source, manager)
        assert rows, f"the demo data should have some {source}"
        for row in rows:
            assert set(row) == set(allowed), f"{source} row is missing or has extra fields"


def test_format_values_read_plainly():
    assert E.format_value(dt.date(2026, 11, 19)) == "Nov 19, 2026"
    assert E.format_value(True) == "Yes"
    assert E.format_value(None) == ""
    assert E.format_value(2.456) == 2.46
