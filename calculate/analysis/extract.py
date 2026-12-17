"""Write one finding to an Excel file: every affected row, each with the suggested fix.

The page shows only the first few lines of evidence; this is the full list, so the person can open the file the problem
is in and go through every row.  The workbook has two sheets:

* ``Problem``  what was found, how serious, in which file, what it means and what to do about it;
* ``Items``    one row per affected row/item, with the columns the check recorded (``Excel row`` is the row to go to in the
               source file) and a final ``Suggested fix`` column (the row's own fix when the check has one, else the finding's).
"""
from __future__ import annotations

import math
import re
from datetime import datetime
from pathlib import Path

from calculate.analysis.findings import AnalysisReport, Finding

FIX_COLUMN = "Suggested fix"
_MAX_TEXT = 32000                      # an Excel cell holds 32,767 characters


def safe_file_name(finding: Finding, when: datetime | None = None) -> str:
    """A file name for the finding that is valid on any computer: ``produzione_no_dyeing_day_20261210_2112.xlsx``."""
    stem = re.sub(r"[^A-Za-z0-9]+", "_", finding.check).strip("_").lower()[:60] or "finding"
    return f"{stem}_{(when or datetime.now()):%Y%m%d_%H%M}.xlsx"


def item_columns(finding: Finding) -> list[str]:
    """The columns of the Items sheet: the keys of the items in order of first appearance, then the fix column."""
    columns: list[str] = []
    for item in finding.items:
        for key in item:
            if key != FIX_COLUMN and key not in columns:
                columns.append(key)
    return columns or ["Detail"]


def _clean(value):
    """A value Excel can hold: no NaN, numpy numbers as plain ones, long text cut."""
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):      # numpy scalar
        try:
            value = value.item()
        except (TypeError, ValueError):
            pass
    if isinstance(value, str) and len(value) > _MAX_TEXT:
        return value[:_MAX_TEXT] + "..."
    return value


def _put(cell, value) -> None:
    value = _clean(value)
    cell.value = value
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")) and not _looks_numeric(value):
        cell.data_type = "s"                                 # text that merely starts like a formula stays text


def _looks_numeric(text: str) -> bool:
    try:
        float(text.replace(",", ""))
        return True
    except ValueError:
        return False


def _number_format(column: str, value) -> str | None:
    value = _clean(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    name = column.casefold()
    if "share" in name:
        return "0.0%"
    if "%" in name:
        return '0"%"' if isinstance(value, int) else '0.0"%"'
    return None


def write_finding_workbook(finding: Finding, report: AnalysisReport | None, path: str | Path) -> int:
    """Write the extract of *finding* to *path* and return how many item rows it holds."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    from utility.excel_io import safe_save_workbook

    book = Workbook()
    problem = book.active
    problem.title = "Problem"
    source_file = ""
    if report is not None and finding.source:
        source_file = report.source_files.get(finding.source, "")
    rows = [
        ("Finding", finding.title), ("Severity", finding.severity.label), ("Area", finding.area), ("Check", finding.check),
        ("Source", finding.source), ("Source file", source_file), ("Affected rows / items", finding.count),
        ("What it means", finding.detail), ("What to do", finding.action),
        ("Exported", f"{datetime.now():%d/%m/%Y %H:%M}"),
    ]
    if any("Excel row" in item for item in finding.items):
        rows.append(("Excel row", "In the Items sheet, 'Excel row' is the row number to go to in the source file."))
    for label, value in rows:
        problem.append([label, ""])
        _put(problem.cell(problem.max_row, 2), value)
        problem.cell(problem.max_row, 1).font = Font(bold=True)
    problem.column_dimensions["A"].width = 24
    problem.column_dimensions["B"].width = 110
    problem.sheet_view.showGridLines = False
    label_fill = PatternFill("solid", fgColor="E8EEF5")
    for row in problem.iter_rows():
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        row[0].fill = label_fill
        row[0].font = Font(bold=True, color="16324F")
        problem.row_dimensions[row[0].row].height = 30
    problem.freeze_panes = "A1"

    sheet = book.create_sheet("Items")
    columns = item_columns(finding)
    header = columns + [FIX_COLUMN]
    sheet.append(header)
    items = list(finding.items) or [{columns[0]: finding.title}]
    for item in items:
        sheet.append([None] * len(header))
        number = sheet.max_row
        for index, column in enumerate(columns, start=1):
            value = item.get(column, "")
            cell = sheet.cell(number, index)
            _put(cell, value)
            number_format = _number_format(column, value)
            if number_format:
                cell.number_format = number_format
        _put(sheet.cell(number, len(header)), item.get(FIX_COLUMN) or finding.action)

    fill = PatternFill("solid", fgColor="16324F")
    stripe_fill = PatternFill("solid", fgColor="F1F5F9")
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    sheet.row_dimensions[1].height = 30
    for index, name in enumerate(header, start=1):
        longest = max([len(str(name))] + [len(str(sheet.cell(r, index).value or "")) for r in range(2, min(sheet.max_row, 200) + 1)])
        sheet.column_dimensions[get_column_letter(index)].width = min(max(12, longest + 2), 70 if name == FIX_COLUMN else 60)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.sheet_view.showGridLines = False
    for row_index, row in enumerate(sheet.iter_rows(min_row=2), start=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if row_index % 2 == 0:
                cell.fill = stripe_fill

    safe_save_workbook(book, Path(path))
    return len(items)
