"""Pages for importing vendors, assets, PM schedules and parts from CSV files.

Managers and administrators only. Each import is two steps: check the file (nothing is saved),
then import it. The file is kept briefly on the server between the two steps, and deleted after
the import or when the check fails.
"""
import pathlib
import re
import secrets

import datetime as dt

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for

from . import importer as imp
from .routes import db, require_manager, visible_properties

bp_import = Blueprint("imports", __name__, url_prefix="/import")

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")


def _staging_dir() -> pathlib.Path:
    folder = pathlib.Path(current_app.config["UPLOAD_FOLDER"]) / "imports"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _kind_or_404(kind: str) -> str:
    if kind not in imp.SPECS:
        abort(404)
    return kind


def _property_or_flash(property_id: str | None):
    """The property must be one this person can see."""
    allowed = {p.id: p for p in visible_properties()}
    return allowed.get(property_id or "")


def _example_rows(kind: str) -> tuple[list[str], list[list[str]]]:
    raw = imp.template_path(kind).read_bytes()
    headers, rows, _, _, _ = imp.read_rows(raw, kind)
    return headers, [[row.get(h, "") for h in headers] for _, row in rows]


@bp_import.get("/")
def index():
    require_manager()
    kinds = [{"key": k, "label": v["label"], "matches": v["matches"]} for k, v in imp.SPECS.items()]
    return render_template("import_index.html", kinds=kinds, properties=visible_properties())


@bp_import.get("/guide/<kind>")
def guide(kind):
    require_manager()
    kind = _kind_or_404(kind)
    headers, examples = _example_rows(kind)
    return render_template("import_guide.html", kind=kind, label=imp.SPECS[kind]["label"],
                           columns=imp.column_help(kind), headers=headers, examples=examples,
                           matches=imp.SPECS[kind]["matches"])


@bp_import.get("/export/<kind>")
def export(kind):
    """Current records for one property, as CSV or Excel, ready to edit and import again."""
    require_manager()
    kind = _kind_or_404(kind)
    prop = _property_or_flash(request.args.get("property_id"))
    if prop is None:
        abort(404)
    fmt = "xlsx" if request.args.get("fmt") == "xlsx" else "csv"
    headers, rows = imp.export_table(db(), kind, prop.id)
    stamp = dt.date.today().isoformat()
    safe_prop = re.sub(r"[^A-Za-z0-9]+", "-", prop.name).strip("-") or "property"
    filename = f"{kind}-{safe_prop}-{stamp}.{fmt}"
    if fmt == "xlsx":
        data = imp.build_xlsx(kind, headers, rows)
        mimetype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        data = imp.build_csv(headers, rows)
        mimetype = "text/csv"
    return Response(data, mimetype=mimetype,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@bp_import.get("/template/<kind>.csv")
def template(kind):
    require_manager()
    kind = _kind_or_404(kind)
    return Response(imp.template_text(kind), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=import-{kind}-template.csv"})


@bp_import.post("/check")
def check():
    require_manager()
    kind = _kind_or_404(request.form.get("kind", ""))
    prop = _property_or_flash(request.form.get("property_id"))
    upload = request.files.get("file")
    if prop is None:
        flash("Choose the property these records belong to, then try again.", "error")
        return redirect(url_for("imports.index"))
    if upload is None or not upload.filename:
        flash("Choose a CSV or Excel file to upload.", "error")
        return redirect(url_for("imports.index"))
    if not upload.filename.lower().endswith((".csv", ".xlsx")):
        flash("That file is not a CSV or Excel file. Save it as CSV (Comma delimited) or Excel (.xlsx) and try again.", "error")
        return redirect(url_for("imports.index"))
    raw = upload.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        flash("That file is larger than 2 MB. Split it into smaller files and import each one.", "error")
        return redirect(url_for("imports.index"))

    token = secrets.token_urlsafe(24)
    (_staging_dir() / f"{token}.csv").write_bytes(raw)
    report = imp.check(db(), kind, prop.id, raw)
    return render_template("import_check.html", kind=kind, label=imp.SPECS[kind]["label"],
                           report=report, prop=prop, token=token,
                           summary=imp.summary_sentence(report), columns=imp.column_help(kind))


@bp_import.post("/apply")
def apply():
    require_manager()
    kind = _kind_or_404(request.form.get("kind", ""))
    prop = _property_or_flash(request.form.get("property_id"))
    token = request.form.get("token", "")
    if prop is None or not TOKEN_RE.match(token):
        flash("This import has expired. Upload the file again.", "error")
        return redirect(url_for("imports.index"))
    path = _staging_dir() / f"{token}.csv"
    if not path.exists():
        flash("This import has expired. Upload the file again.", "error")
        return redirect(url_for("imports.index"))
    raw = path.read_bytes()
    session_db = db()
    report = imp.check(session_db, kind, prop.id, raw)  # check again: the data may have changed since
    if not report.ok:
        session_db.rollback()
        return render_template("import_check.html", kind=kind, label=imp.SPECS[kind]["label"],
                               report=report, prop=prop, token=token,
                               summary=imp.summary_sentence(report), columns=imp.column_help(kind))
    counts = imp.apply(session_db, report)
    path.unlink(missing_ok=True)
    flash(f"Import finished: {counts['create']} added, {counts['update']} updated.", "ok")
    return redirect(url_for("main.dashboard"))
