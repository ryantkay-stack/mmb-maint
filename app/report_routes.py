"""Report builder pages (Release A): build, save, run, export, copy and delete reports, and the shared
formula library.

Anyone signed in can build and run reports, and see only the data they can see elsewhere in the app.
Only a report's owner can change or delete it. Managers and administrators change the shared formulas.
"""
import csv
import datetime as dt
import io
import json
import re

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from sqlalchemy import select

from . import services
from .models import ReportAnswer, ReportFormula, SavedReport, utcnow
from .reports import engine as E
from .reports import expr
from .reports.sources import SOURCES, available_fields
from .routes import db, me, require_manager

bp_reports = Blueprint("reports", __name__, url_prefix="/reports")


@bp_reports.app_template_filter("fromjson")
def _fromjson(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return {}

PREVIEW_LINES = 300
_FORMULA_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


# ---- Helpers --------------------------------------------------------------------------------------

def _library() -> dict[str, str]:
    return {f.name: f.expression for f in db().scalars(select(ReportFormula))}


def _report_or_404(report_id: str) -> SavedReport:
    report = db().get(SavedReport, report_id)
    if report is None:
        abort(404)
    return report


def _owner_or_403(report: SavedReport):
    if report.owner_id != me().id:
        abort(403)


def _today() -> dt.date:
    return services.local_today()


def _all_field_names() -> set[str]:
    return {f.key for source in SOURCES.values() for f in source["fields"]}


def _builder_context(definition: dict, report: SavedReport | None = None, errors=None, name=None):
    user = me()
    fields = {}
    hidden = {}
    for key in SOURCES:
        allowed, hidden_here = available_fields(key, user)
        fields[key] = [{"key": f.key, "label": f.label, "kind": f.kind, "cost": f.cost} for f in allowed.values()]
        hidden[key] = len(hidden_here)  # a count only: the names of hidden fields are not sent to the page
    library = [{"name": f.name, "description": f.description or "", "expression": f.expression}
               for f in db().scalars(select(ReportFormula).order_by(ReportFormula.name))]
    return {
        "definition": definition,
        "report": report,
        "errors": errors or [],
        "report_name": name if name is not None else (report.name if report else ""),
        "sources": [{"key": k, "label": v["label"]} for k, v in SOURCES.items()],
        "fields_json": fields,
        "library": library,
        "param_types": [{"key": k, "label": v} for k, v in E.PARAM_TYPE_LABELS.items()],
        "quick_ranges": E.QUICK_RANGES,
        "can_edit_formulas": user.role in ("Administrator", "Manager"),
        "limits": {"columns": E.MAX_COLUMNS, "groups": E.MAX_GROUPS, "totals": E.MAX_TOTALS,
                   "filters": E.MAX_FILTERS, "parameters": E.MAX_PARAMETERS, "formulas": E.MAX_FORMULAS},
        "hidden_json": hidden,
    }


def default_answers(parameters: list[dict]) -> dict:
    """Each question's default, in the same shape the answers come in."""
    out = {}
    for p in parameters:
        d = p.get("default")
        if p["type"] == "date_range":
            if isinstance(d, str) and d:
                out[p["name"]] = {"quick": d}
            elif isinstance(d, dict):
                out[p["name"]] = {"quick": "custom", "start": d.get("start") or "", "end": d.get("end") or ""}
            else:
                out[p["name"]] = {"quick": "last_30"}
        elif p["type"] == "pick_many":
            out[p["name"]] = {"values": list(d or [])}
        elif p["type"] == "yes_no":
            out[p["name"]] = {"value": "yes" if d in (True, "yes", "true", "1") else ("no" if d not in (None, "") else "")}
        else:
            out[p["name"]] = {"value": "" if d is None else str(d)}
    return out


def answers_from_args(parameters: list[dict], args, getlist) -> dict:
    """The answers submitted on the question form. A question left out of the form keeps its default."""
    answers = default_answers(parameters)
    for p in parameters:
        n = p["name"]
        if p["type"] == "date_range":
            if f"p_{n}_quick" in args or f"p_{n}_start" in args or f"p_{n}_end" in args:
                answers[n] = {"quick": args.get(f"p_{n}_quick", "custom"),
                              "start": args.get(f"p_{n}_start", ""), "end": args.get(f"p_{n}_end", "")}
        elif p["type"] == "pick_many":
            if f"p_{n}" in args:
                answers[n] = {"values": getlist(f"p_{n}")}
        elif f"p_{n}" in args:
            answers[n] = {"value": args.get(f"p_{n}", "")}
    return answers


def _remembers(report: SavedReport) -> bool:
    try:
        return bool(json.loads(report.definition).get("remember_answers", True))
    except ValueError:
        return True


def _stored_answers(report: SavedReport) -> dict | None:
    row = db().scalar(select(ReportAnswer).where(ReportAnswer.user_id == me().id,
                                                 ReportAnswer.report_id == report.id))
    if row is None:
        return None
    try:
        return json.loads(row.answers)
    except ValueError:
        return None


def _remember(report: SavedReport, parameters: list[dict], answers: dict):
    keep = {p["name"]: answers[p["name"]] for p in parameters if not p.get("ask_every_time") and p["name"] in answers}
    row = db().scalar(select(ReportAnswer).where(ReportAnswer.user_id == me().id,
                                                 ReportAnswer.report_id == report.id))
    if row is None:
        row = ReportAnswer(user_id=me().id, report_id=report.id, answers="{}")
        db().add(row)
    row.answers = json.dumps(keep)
    row.updated_at = utcnow()
    db().commit()


def _checked(report: SavedReport):
    """The report's definition checked again now (fields, permissions and shared formulas may have changed)."""
    raw = json.loads(report.definition)
    return E.validate(raw, me(), _library())


def _prompt_answers(report: SavedReport, parameters: list[dict]) -> dict:
    """Answers to show on the question form: the person's last answers, then the defaults."""
    answers = default_answers(parameters)
    stored = _stored_answers(report) if _remembers(report) else None
    if stored:
        for p in parameters:
            if not p.get("ask_every_time") and p["name"] in stored:
                answers[p["name"]] = stored[p["name"]]
    for p in parameters:
        if p.get("ask_every_time"):
            answers[p["name"]] = {"quick": "custom", "start": "", "end": ""} if p["type"] == "date_range" else (
                {"values": []} if p["type"] == "pick_many" else {"value": ""})
    return answers


def _options(parameters: list[dict]) -> dict:
    """Choices for pick-one and pick-several questions: typed lists, or the values a field has in the data."""
    out = {}
    for p in parameters:
        if p["type"] not in ("pick_one", "pick_many"):
            continue
        if p.get("options"):
            out[p["name"]] = p["options"]
        elif p.get("options_field"):
            # Only what the person can see: the values come from the rows they are allowed to read.
            source = next((k for k, src in SOURCES.items()
                           if any(f.key == p["options_field"] for f in src["fields"])), None)
            out[p["name"]] = E.distinct_values(db(), me(), source, p["options_field"], _today()) if source else []
        else:
            out[p["name"]] = []
    return out


def _run_definition(report: SavedReport, definition: dict, answers: dict, limit: int):
    values, problems = E.resolve_parameters(definition["parameters"], answers, _today())
    if problems:
        return None, problems
    try:
        result = E.run(db(), me(), definition, _library(), values, _today(), row_limit=limit)
    except E.ReportTimeout as err:
        return None, [str(err)]
    except E.ReportTooLarge as err:
        return None, [f"This report has {err.count} rows. The limit is {err.limit}. Narrow the questions or filters and run it again."]
    return (result, values), []


# ---- Pages ----------------------------------------------------------------------------------------

@bp_reports.get("/")
def index():
    reports = db().scalars(select(SavedReport).order_by(SavedReport.name)).all()
    formulas = db().scalars(select(ReportFormula).order_by(ReportFormula.name)).all()
    return render_template("reports_index.html", reports=reports, formulas=formulas,
                           sources=SOURCES, me_id=me().id, can_edit_formulas=me().role in ("Administrator", "Manager"))


@bp_reports.get("/new")
def new_report():
    source = request.args.get("source") or "work_orders"
    if source not in SOURCES:
        abort(404)
    return render_template("report_builder.html", **_builder_context(E.blank_definition(source)))


@bp_reports.get("/<report_id>/edit")
def edit_report(report_id):
    report = _report_or_404(report_id)
    _owner_or_403(report)
    return render_template("report_builder.html", **_builder_context(json.loads(report.definition), report))


@bp_reports.post("/save")
def save_report():
    report_id = request.form.get("report_id") or ""
    name = (request.form.get("name") or "").strip()[:120]
    try:
        raw = json.loads(request.form.get("definition") or "{}")
    except ValueError:
        raw = {}
    report = db().get(SavedReport, report_id) if report_id else None
    if report is not None:
        _owner_or_403(report)
    clean, errors = E.validate(raw, me(), _library())
    if not name:
        errors.insert(0, "Give the report a name.")
    if errors:
        return render_template("report_builder.html", **_builder_context(raw, report, errors, name)), 400
    clean["title"] = clean["title"] or name
    if report is None:
        report = SavedReport(name=name, owner_id=me().id, definition=json.dumps(clean))
        db().add(report)
    else:
        report.name = name
        report.definition = json.dumps(clean)
    db().commit()
    flash(f"Report '{name}' is saved.", "ok")
    return redirect(url_for("reports.run_report", report_id=report.id))


@bp_reports.post("/preview")
def preview():
    """The first rows of a report as it is being built, with any problems in plain words. Nothing is saved."""
    try:
        raw = request.get_json(force=True) or {}
    except Exception:
        return {"errors": ["The report could not be read. Try again."], "html": ""}, 400
    clean, errors = E.validate(raw, me(), _library())
    if errors:
        return {"errors": errors, "html": ""}
    answers = default_answers(clean["parameters"])
    out, problems = _run_definition(None, clean, answers, E.ROW_LIMIT_SCREEN)
    if problems:
        return {"errors": problems, "html": ""}
    result, _ = out
    total_lines = len(result.lines)
    # The preview is for checking the layout, so it shows only the first lines. The saved report shows all.
    result.lines = result.lines[:PREVIEW_LINES]
    html = render_template("report_output.html", result=result, preview=True,
                           options={}, answers_text=[], report=None)
    return {"errors": [], "html": html, "rows": result.row_count, "warnings": result.warnings,
            "truncated": total_lines > PREVIEW_LINES}


@bp_reports.get("/<report_id>")
def run_report(report_id):
    report = _report_or_404(report_id)
    definition, errors = _checked(report)
    if errors:
        return render_template("report_run.html", report=report, definition=definition, errors=errors,
                               prompt=False, result=None, answers=None, options={}, owner=_owner_name(report)), 400
    params = definition["parameters"]
    asked = any(k.startswith("p_") for k in request.args) or request.args.get("run")
    if params and not asked:
        answers = _prompt_answers(report, params)
        return render_template("report_run.html", report=report, definition=definition, errors=[],
                               prompt=True, result=None, answers=answers, options=_options(params),
                               owner=_owner_name(report))
    answers = answers_from_args(params, request.args, request.args.getlist)
    if params and definition["remember_answers"] and _remembers(report):
        _remember(report, params, answers)
    out, problems = _run_definition(report, definition, answers, E.ROW_LIMIT_SCREEN)
    if problems:
        return render_template("report_run.html", report=report, definition=definition, errors=problems,
                               prompt=bool(params), result=None,
                               answers=answers, options=_options(params), owner=_owner_name(report))
    result, values = out
    export_query = _query_string(request.args)
    return render_template("report_run.html", report=report, definition=definition, errors=[],
                           prompt=False, result=result, answers=answers, options={},
                           answers_text=E.describe_answers(params, values), owner=_owner_name(report),
                           export_query=export_query, printing=request.args.get("print") == "1")


@bp_reports.get("/<report_id>/export")
def export_report(report_id):
    report = _report_or_404(report_id)
    definition, errors = _checked(report)
    fmt = "xlsx" if request.args.get("fmt") == "xlsx" else "csv"
    if errors:
        abort(400)
    params = definition["parameters"]
    answers = answers_from_args(params, request.args, request.args.getlist)
    out, problems = _run_definition(report, definition, answers, E.ROW_LIMIT_EXPORT)
    if problems:
        return render_template("report_run.html", report=report, definition=definition, errors=problems,
                               prompt=bool(params), result=None, answers=answers, options={},
                               owner=_owner_name(report)), 400
    result, values = out
    stamp = _today().isoformat()
    safe = re.sub(r"[^A-Za-z0-9]+", "-", report.name).strip("-") or "report"
    if fmt == "xlsx":
        from .reports.export import build_xlsx
        data = build_xlsx(result)
        mimetype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        from .reports.export import build_csv
        data = build_csv(result)
        mimetype = "text/csv"
    return Response(data, mimetype=mimetype,
                    headers={"Content-Disposition": f'attachment; filename="{safe}-{stamp}.{fmt}"'})


@bp_reports.post("/<report_id>/copy")
def copy_report(report_id):
    report = _report_or_404(report_id)
    copy = SavedReport(name=f"Copy of {report.name}"[:120], owner_id=me().id, definition=report.definition)
    db().add(copy)
    db().commit()
    flash("A copy is yours to change.", "ok")
    return redirect(url_for("reports.edit_report", report_id=copy.id))


@bp_reports.post("/<report_id>/delete")
def delete_report(report_id):
    report = _report_or_404(report_id)
    _owner_or_403(report)
    name = report.name
    for answer in db().scalars(select(ReportAnswer).where(ReportAnswer.report_id == report.id)).all():
        db().delete(answer)
    db().delete(report)
    db().commit()
    flash(f"Report '{name}' is deleted.", "ok")
    return redirect(url_for("reports.index"))


# ---- Shared formulas --------------------------------------------------------------------------------

def _formula_problem(name: str, text: str, editing_id: str | None) -> str | None:
    if not _FORMULA_NAME.match(name):
        return "The name must start with a letter and use only lower case letters, numbers and underscores."
    if name in _all_field_names():
        return f"'{name}' is the name of a field. Choose another name."
    others = {f.name for f in db().scalars(select(ReportFormula)) if f.id != editing_id}
    if name in others:
        return f"There is already a formula called '{name}'."
    try:
        expr.parse(text)
    except expr.FormulaError as err:
        return err.message
    library = {f.name: f.expression for f in db().scalars(select(ReportFormula)) if f.id != editing_id}
    library[name] = text
    problems = expr.check_syntax(expr.parse(text), _all_field_names(), set(), set(library))
    if problems:
        return problems[0]
    cycle = expr.find_cycle(expr.formula_names(library))
    if cycle:
        return "This formula would refer to itself through: " + " → ".join(cycle) + "."
    return None


@bp_reports.get("/formulas")
def formulas_page():
    formulas = db().scalars(select(ReportFormula).order_by(ReportFormula.name)).all()
    return render_template("report_formulas.html", formulas=formulas,
                           can_edit=me().role in ("Administrator", "Manager"),
                           fields=sorted(_all_field_names()))


@bp_reports.post("/formulas")
def add_formula():
    require_manager()
    name = (request.form.get("name") or "").strip()
    text = (request.form.get("expression") or "").strip()
    desc = (request.form.get("description") or "").strip()[:300]
    problem = _formula_problem(name, text, None)
    if problem:
        flash(problem, "error")
        return redirect(url_for("reports.formulas_page"))
    db().add(ReportFormula(name=name, expression=text, description=desc, updated_by_id=me().id))
    db().commit()
    flash(f"Formula '{name}' is saved. Every report that uses it will pick up the change.", "ok")
    return redirect(url_for("reports.formulas_page"))


@bp_reports.post("/formulas/<formula_id>")
def update_formula(formula_id):
    require_manager()
    formula = db().get(ReportFormula, formula_id)
    if formula is None:
        abort(404)
    text = (request.form.get("expression") or "").strip()
    desc = (request.form.get("description") or "").strip()[:300]
    problem = _formula_problem(formula.name, text, formula.id)
    if problem:
        flash(problem, "error")
        return redirect(url_for("reports.formulas_page"))
    formula.expression = text
    formula.description = desc
    formula.updated_by_id = me().id
    db().commit()
    flash(f"Formula '{formula.name}' is updated. Reports that use it show the new rule from now on.", "ok")
    return redirect(url_for("reports.formulas_page"))


@bp_reports.post("/formulas/<formula_id>/delete")
def delete_formula(formula_id):
    require_manager()
    formula = db().get(ReportFormula, formula_id)
    if formula is None:
        abort(404)
    name = formula.name
    db().delete(formula)
    db().commit()
    flash(f"Formula '{name}' is removed. Reports that used it now show an error until it is fixed.", "ok")
    return redirect(url_for("reports.formulas_page"))


# ---- Small helpers used by templates ------------------------------------------------------------

def _owner_name(report: SavedReport) -> str:
    return report.owner.display_name if report.owner else ""


def _query_string(args) -> str:
    keep = [(k, v) for k, v in args.items(multi=True) if k.startswith("p_")]
    from urllib.parse import urlencode
    return urlencode(keep)
