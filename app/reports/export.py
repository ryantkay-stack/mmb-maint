"""Report output as CSV and Excel. Both follow the same lines as the screen, so the numbers match."""
import csv
import io


def _rows(result):
    """Each line of the report as a row of text or numbers, in the order it shows on screen."""
    width = len(result.columns)
    rows = [list(result.columns)]
    for line in result.lines:
        if line["kind"] == "header":
            rows.append([line["label"]] + [""] * (width - 1 if width else 0))
        elif line["kind"] == "detail":
            cells = list(line["cells"])
            rows.append(cells + [""] * (width - len(cells)) if width else cells)
        elif line["kind"] == "footer":
            text = "; ".join(f"{t['label']}: {t['value']}" for t in line["totals"])
            rows.append([f"{line['label']} ({text})"] + [""] * (width - 1 if width else 0))
    if result.grand:
        rows.append(["Grand total"] + [""] * (width - 1 if width else 0))
        rows.append([f"{t['label']}" for t in result.grand])
        rows.append([t["value"] for t in result.grand])
    return rows


def build_csv(result) -> bytes:
    """Column names, then the detail rows only. Group headers and totals are left out, as the design asks;
    use Excel to get them."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(result.columns)
    for line in result.lines:
        if line["kind"] == "detail":
            writer.writerow(line["cells"])
    return out.getvalue().encode("utf-8-sig")


def build_xlsx(result) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "Report"
    bold = Font(bold=True)
    header_rows = {1}
    for n, row in enumerate(_rows(result), start=1):
        sheet.append(row)
        if n in header_rows:
            for cell in sheet[n]:
                cell.font = bold
    for line_no, line in enumerate(result.lines, start=2):
        if line["kind"] in ("header", "footer"):
            for cell in sheet[line_no]:
                cell.font = bold
    if result.chart:
        data = book.create_sheet("Chart data")
        data.append(["Group", result.chart["name"]])
        for label, value in zip(result.chart["labels"], result.chart["values"]):
            data.append([label, value])
        data.cell(row=1, column=1).font = bold
        data.cell(row=1, column=2).font = bold
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()
