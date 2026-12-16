"""Write a corrected copy of a PRODUZIONE report: shifted rows realigned, the dyeing day filled in.

The original file is never opened for writing.  The corrected copy keeps the sheet exactly as it was (formats,
widths, conditional formats): only the cells of rows that were out of place, and the unnamed last column, change.
A second workbook, the fix log, lists every changed row and every value that was taken out of a row, so nothing
is lost without a trace.

Rules (see ``layout_repair``):
* a row is repaired only when it proves itself (``Time Diff.`` = ``Actual time`` − ``Theoric Time``);
* the last column holds the day the colour was dyed = the day of ``End``; a row that already has a date keeps it;
* a number found in the date cell is moved to the next column and the date takes its place.
"""
from __future__ import annotations

import datetime as _dt
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from calculate.analysis import layout_repair as lr
from calculate.analysis.readers import HEADER_HINTS, datetime_value, norm

_DATE_FORMAT_FALLBACK = r"dd\-mm\-yyyy"


@dataclass
class ChangedRow:
    excel_row: int
    partita: str
    machine: str
    kind: str
    date: str
    moved: str                      # "Time Diff. -> Actual time, ..." (what moved)
    dropped: list[tuple[str, object]] = field(default_factory=list)
    reason: str = ""
    day_basis: str = ""             # why the dyeing day was written, or why it was left for review
    cells: list[tuple[int, str, object, object]] = field(default_factory=list)   # (position, column, original, final) of every cell that changed
    start: str = ""
    end: str = ""


@dataclass
class FixReport:
    source: Path
    output: Path
    log: Path
    sheet: str = ""
    rows_read: int = 0
    kinds: Counter = field(default_factory=Counter)
    dates: Counter = field(default_factory=Counter)
    changed: list[ChangedRow] = field(default_factory=list)
    unrepairable: list[ChangedRow] = field(default_factory=list)
    existing_dates: int = 0
    existing_equal_end: int = 0
    empty_actual_left: int = 0      # rows whose Actual time is empty although the rest is in place (not filled)
    review: list[ChangedRow] = field(default_factory=list)      # rows whose dyeing day was left empty for a person to decide
    date_rule: lr.DateRule = field(default_factory=lr.DateRule)


def _find_header_row(ws) -> int:
    """1-based row of the header: the row among the first 20 that holds most of the PRODUZIONE header names."""
    wanted = set(HEADER_HINTS["produzione"])
    best_row, best_hits = 0, 0
    for r in range(1, 21):
        hits = len({norm(c.value) for c in ws[r] if c.value is not None} & wanted)
        if hits > best_hits:
            best_row, best_hits = r, hits
    if best_hits < 5:
        raise ValueError("this does not look like a PRODUZIONE report (header row not found)")
    return best_row


def _show(value) -> str:
    """A cell as it reads in the log."""
    if value is None:
        return "(empty)"
    if isinstance(value, _dt.datetime):
        return f"{value:%Y-%m-%d}" if (value.hour, value.minute, value.second) == (0, 0, 0) else f"{value:%Y-%m-%d %H:%M:%S}"
    if isinstance(value, _dt.time):
        return f"{value:%H:%M:%S}"
    return str(value)


def _describe_moves(outcome: lr.RowRepair, layout: lr.Layout) -> str:
    moved = [(d, s) for d, s in sorted(outcome.source_of.items()) if s is not None and s != d]
    return ", ".join(f"{layout.name(s)} -> {layout.name(d)}" for d, s in moved)


_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _sheet_xml_path(archive) -> str:
    """Path inside the xlsx of the first sheet's XML."""
    from lxml import etree
    book = etree.fromstring(archive.read("xl/workbook.xml"))
    first = book.find(f"{{{_MAIN}}}sheets/{{{_MAIN}}}sheet")
    rid = first.get(f"{{{_REL}}}id")
    rels = etree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    for rel in rels.findall(f"{{{_PKG_REL}}}Relationship"):
        if rel.get("Id") == rid:
            target = rel.get("Target")
            return target.lstrip("/") if target.startswith("/") else "xl/" + target
    raise ValueError("the first sheet of the workbook could not be located")


def _column_index(ref: str) -> int:
    from openpyxl.utils import column_index_from_string
    return column_index_from_string("".join(ch for ch in ref if ch.isalpha())) - 1


def _excel_serial(day: _dt.datetime) -> int:
    return (day - _dt.datetime(1899, 12, 30)).days


def _same(new, old) -> bool:
    return type(new) is type(old) and new == old


def fix_workbook(source: str | Path, output: str | Path | None = None, log: str | Path | None = None) -> FixReport:
    """Write ``output`` (the corrected copy) and ``log``; ``source`` is only read.

    The values are classified through openpyxl, but the corrected copy is made by editing the cells of the changed rows
    in the sheet's XML and copying every other part of the .xlsx unchanged: openpyxl would re-save every number with
    16 digits and change weights such as 224.66666666666666 in rows that are not touched.
    """
    import zipfile

    import openpyxl
    from lxml import etree

    source = Path(source)
    output = Path(output) if output else source.with_name(source.stem + "_fixed.xlsx")
    log = Path(log) if log else source.with_name(source.stem + "_fix_log.xlsx")
    if output.resolve() == source.resolve() or log.resolve() == source.resolve():
        raise ValueError("the corrected copy must not overwrite the original file")

    workbook = openpyxl.load_workbook(source)
    ws = workbook.worksheets[0]
    header_row = _find_header_row(ws)
    headers = [c.value for c in ws[header_row]]
    layout = lr.Layout.from_columns(["" if h is None else h for h in headers])
    if layout is None:
        raise ValueError("the PRODUZIONE header is missing columns the repair needs")
    report = FixReport(source, output, log, sheet=ws.title)
    partita_col = next((i for i, h in enumerate(headers) if norm(h) == "partia col"), None)
    machine_col = next((i for i, h in enumerate(headers) if norm(h) == "machine name"), None)

    width = layout.width
    entries = []                                              # (Excel row, the row's cells) of every non-empty row
    for r in range(header_row + 1, ws.max_row + 1):
        old = [ws.cell(r, p + 1).value for p in range(width)]
        if not all(v is None for v in old):
            entries.append((r, old))
    # which day a run that crosses midnight is dated by is learned from the rows that already have a date
    report.date_rule = rule = lr.learn_date_rule((old for _r, old in entries), layout)

    plans: list[tuple[int, list, lr.RowRepair]] = []         # (Excel row, old values, repair) of the rows that change
    first_date_row = None
    for r, old in entries:
        report.rows_read += 1
        end = datetime_value(old[layout.end])
        if isinstance(old[layout.date], _dt.datetime):
            first_date_row = first_date_row or r
            report.existing_dates += 1
            report.existing_equal_end += int(end is not None and old[layout.date].date() == end.date())

        outcome = lr.repair_row(old, layout, fill_date=True, date_rule=rule)
        report.kinds[outcome.kind] += 1
        report.dates[outcome.date] += 1
        info = ChangedRow(
            excel_row=r,
            partita="" if partita_col is None else str(old[partita_col] or ""),
            machine="" if machine_col is None else str(old[machine_col] or ""),
            kind=outcome.kind, date=outcome.date, moved=_describe_moves(outcome, layout),
            dropped=[(layout.name(p), v) for p, v in outcome.dropped], reason=outcome.reason, day_basis=outcome.day_basis,
            cells=[(p, layout.name(p), old[p], outcome.values[p]) for p in range(width) if not _same(outcome.values[p], old[p])],
            start=_show(old[layout.start]), end=_show(old[layout.end]))
        if outcome.date == "review":
            report.review.append(info)
        if outcome.kind == lr.UNREPAIRABLE:
            report.unrepairable.append(info)
            continue
        if outcome.kind == lr.OK and old[layout.actual] is None and old[layout.diff] is not None:
            report.empty_actual_left += 1
        if outcome.kind == lr.OK and outcome.date in ("kept", "no_end", "none", "review"):
            continue
        plans.append((r, old, outcome))
        report.changed.append(info)
    if plans and first_date_row is None:
        raise ValueError("no row has a date in the last column yet, so there is no date format to copy")

    with zipfile.ZipFile(source) as archive:
        sheet_path = _sheet_xml_path(archive)
        root = etree.fromstring(archive.read(sheet_path))
        rows = {int(row.get("r")): row for row in root.find(f"{{{_MAIN}}}sheetData").findall(f"{{{_MAIN}}}row")}
        date_ref = f"{openpyxl.utils.get_column_letter(layout.date + 1)}{first_date_row}" if first_date_row else None
        date_style = None
        if date_ref:
            for cell in rows[first_date_row].findall(f"{{{_MAIN}}}c"):
                if cell.get("r") == date_ref:
                    date_style = cell.get("s")
        for r, old, outcome in plans:
            _rewrite_row(rows[r], r, old, outcome, layout, date_style)
        # nothing to change: the sheet is copied exactly as it was (re-serialising it would only change its header)
        data = (etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True) if plans
                else archive.read(sheet_path))
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
            for item in archive.infolist():
                target.writestr(item, data if item.filename == sheet_path else archive.read(item.filename))
    _write_log(report, layout)
    return report


def _rewrite_row(row, excel_row: int, old: list, outcome: lr.RowRepair, layout: lr.Layout, date_style) -> None:
    """Rewrite the cells of one <row> element that the repair changes; every other cell stays as it is."""
    import copy as _copy

    from openpyxl.utils import get_column_letter

    cells = {_column_index(c.get("r")): c for c in row.findall(f"{{{_MAIN}}}c")}
    original = {p: _copy.deepcopy(c) for p, c in cells.items()}          # sources are read from the row as it was
    for position in range(layout.width):
        new_value = outcome.values[position]
        if _same(new_value, old[position]):
            continue
        reference = f"{get_column_letter(position + 1)}{excel_row}"
        source = outcome.source_of.get(position)
        if source is not None and source in original:
            element = _copy.deepcopy(original[source])                    # the value travels with its format
            element.set("r", reference)
        elif isinstance(new_value, _dt.datetime):
            element = row.makeelement(f"{{{_MAIN}}}c", {"r": reference, **({"s": date_style} if date_style else {})})
            etree_value = element.makeelement(f"{{{_MAIN}}}v", {})
            etree_value.text = str(_excel_serial(new_value))
            element.append(etree_value)
        else:                                                              # the cell becomes empty: keep its own format
            element = row.makeelement(f"{{{_MAIN}}}c", {"r": reference})
            if position in cells and cells[position].get("s") is not None:
                element.set("s", cells[position].get("s"))
        if position in cells:
            row.replace(cells[position], element)
        else:
            follower = next((c for p, c in sorted(cells.items()) if p > position), None)
            if follower is not None:
                follower.addprevious(element)
            else:
                row.append(element)
        cells[position] = element
    spans = row.get("spans")
    if spans:
        low, high = (int(x) for x in spans.split(":"))
        indexes = [_column_index(c.get("r")) + 1 for c in row.findall(f"{{{_MAIN}}}c")]
        row.set("spans", f"{min(low, min(indexes))}:{max(high, max(indexes))}")


_KIND_TEXT = {lr.LEFT_SHIFT: ("Realigned: the time cells were one column to the left",
                              "Time Diff. = Actual time - Theoric Time holds after the move"),
              lr.EXTRA_CELLS: ("Realigned: extra cells taken out, customer / colour / times back under their headers",
                               "Time Diff. = Actual time - Theoric Time holds after the move")}


def _correction(item: ChangedRow, layout: lr.Layout, position: int) -> tuple[str, str, str]:
    """(column label, correction type, reason) of one changed cell."""
    if position == layout.date:
        return ("Dyeing day (last column)", "Dyeing day filled from End", item.day_basis)
    if position == layout.date + 1:
        return ("Column after the dyeing day", "A number was in the dyeing-day cell: moved here", item.day_basis)
    kind, reason = _KIND_TEXT.get(item.kind, ("", ""))
    return (layout.name(position), kind, reason)


def _write_log(report: FixReport, layout: lr.Layout) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    kind_names = {lr.OK: "rows already in place", lr.LEFT_SHIFT: "rows shifted one column left (times)",
                  lr.EXTRA_CELLS: "rows with extra cells (customer, colour and times misaligned)",
                  lr.UNREPAIRABLE: "rows left untouched (the repair did not prove itself)"}
    lines = [
        ("PRODUZIONE fix log", ""), ("Original file", report.source.name), ("Corrected copy", report.output.name),
        ("Rows read", report.rows_read), ("", ""),
    ]
    lines += [(label, report.kinds.get(kind, 0)) for kind, label in kind_names.items()]
    lines += [("", ""),
              ("Dyeing day filled from End", report.dates.get("filled", 0)),
              ("Dyeing day already there (kept)", report.dates.get("kept", 0)),
              ("Number found in the date cell, moved one column right", report.dates.get("number_moved", 0)),
              ("Rows without a readable End (no date written)", report.dates.get("no_end", 0)),
              ("Rows left for REVIEW (dyeing day not written, see the Review sheet)", report.dates.get("review", 0)),
              ("", ""),
              ("Rows that already had a date", report.existing_dates),
              ("... of which the date equals the End day", report.existing_equal_end),
              ("Evidence for runs that cross midnight", report.date_rule.describe()),
              ("Rows whose Actual time is empty although everything else is in place (left as they are)", report.empty_actual_left),
              ("", ""),
              ("How a row is repaired", "only if Time Diff. = Actual time - Theoric Time (±2 s) after the move"),
              ("The dyeing day", f"a run that starts and ends on the same day: that day. A run that crosses midnight: its End day, "
                                 f"only if this file proves it ({lr.MIN_RULE_EXAMPLES}+ dated runs of the kind and "
                                 f"{lr.MIN_RULE_AGREEMENT:.0%}+ dated by their End day); otherwise left empty for review. "
                                 "A date that is already there is never changed.")]
    for line in lines:
        summary.append(list(line))
    summary.column_dimensions["A"].width = 78
    summary.column_dimensions["B"].width = 90
    summary["A1"].font = Font(bold=True, size=14)
    for row in summary.iter_rows():
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    rows = book.create_sheet("Changed rows")
    rows.append(["Excel row", "Partia Col", "Machine", "Kind", "Dyeing day", "What moved", "Values taken out of the row", "Dyeing day basis"])
    for item in report.changed + [u for u in report.unrepairable if u not in report.changed]:
        taken = "; ".join(f"{name}: {value}" for name, value in item.dropped) or item.reason
        rows.append([item.excel_row, item.partita, item.machine, item.kind, item.date, item.moved, taken, item.day_basis])

    cells = book.create_sheet("Cell changes")
    cells.append(["Excel row", "Partia Col", "Column", "Original value", "Final value", "Correction type", "Reason"])
    for item in report.changed:
        for position, _name, original, final in item.cells:
            label, kind, reason = _correction(item, layout, position)
            cells.append([item.excel_row, item.partita, label, _show(original), _show(final), kind, reason])

    review = book.create_sheet("Review")
    review.append(["Excel row", "Partia Col", "Machine", "Start", "End", "Why the dyeing day was not written"])
    for item in report.review:
        review.append([item.excel_row, item.partita, item.machine, item.start, item.end, item.day_basis])

    header_fill = PatternFill("solid", fgColor="16324F")
    for sheet, widths in ((rows, (10, 14, 10, 14, 14, 70, 90, 70)), (cells, (10, 14, 28, 28, 28, 60, 60)), (review, (10, 14, 10, 24, 24, 90))):
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
        for index, width in enumerate(widths):
            sheet.column_dimensions[chr(ord("A") + index)].width = width
        sheet.freeze_panes = "A2"
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    book.save(report.log)
