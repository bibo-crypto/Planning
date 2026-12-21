"""
excel_exporter.py — Builds a professional Excel workbook from parsed OrderRow data.

Formatting applied
------------------
* Header row: bold, centred, light blue fill.
* Freeze top row.
* AutoFilter on all columns.
* Numeric columns: right-aligned, number format.
* Date columns: date format.
* Colour column: text format (preserves leading zeros).
* Description column: text wrap + taller row height.
* All columns auto-sized to content (with a reasonable max width).
* Sheet direction: left-to-right.
"""

from __future__ import annotations
from utility.excel_io import safe_save_workbook

from datetime import datetime
from pathlib import Path
from typing import Collection, Mapping, Sequence

import openpyxl
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from parsers.pdf_parser import OrderRow
from pipelines.ordini_elvy import build_ordini_elvy_rows, match_raw_yarn
from utility.column_selection import pick_columns
from utility.utils import logger

# ---------------------------------------------------------------------------
# Column definitions
# ---------------------------------------------------------------------------

# Each tuple: (header_label, attribute_name, data_type)
# data_type: "text" | "number" | "integer" | "date"
COLUMNS: list[tuple[str, str, str]] = [
    ("POD No",              "pod_no",              "text"),
    ("Po Date",             "po_date",             "date"),
    ("Pos",                 "pos",                 "integer"),
    ("Article No",          "article_no",          "text"),
    ("Articolo Delta",      "articolo_delta",      "text"),
    ("COLOREDFM",           "coloredfm",           "text"),
    ("CLDESCR",             "cldescr",             "text"),
    ("Livello",             "livello",              "number"),
    ("Prezzo",              "prezzo",               "number"),
    ("Article Description", "article_description", "text"),
    ("Yarn",                "yarn",                "text"),
    ("Nm",                  "nm",                  "text"),
    ("Ne",                  "ne",                  "text"),
    ("Dye Type",            "dye_type",            "text"),
    ("Lot",                 "lot",                 "text"),
    ("Colour",              "colour",              "text"),
    ("Reference to",        "reference_to",        "text"),
    ("Quantity /Cones",     "quantity_cones",      "number"),
    ("Abbina",              "abbina",              "text"),
    ("Quantity /Kg",        "quantity_kg",         "number"),
    ("Price in $",          "price_usd",           "number"),
    ("Value in USD",        "value_usd",           "number"),
    ("Ship Date",           "ship_date",           "date"),
    ("Check Articolo",      "check_articolo",      "text"),
]

# "Ordini ELVY" sheet — derived columns, see ordini_elvy.py.
# Header labels match EXCEL_PER_ORDINE_VENDITA_EGITTO.xlsx exactly, so this
# sheet's data can be copied straight into that template.
ORDINI_ELVY_COLUMNS: list[tuple[str, str, str]] = [
    ("CLIENTE",              "cliente",              "integer"),
    ("ARTICOLO",             "articolo_delta",       "text"),
    ("COLORE",               "coloredfm",            "integer"),
    ("Q.TA",                 "quantity_cones",       "integer"),
    ("CONSEGNA",             "data_consegna",        "date"),
    ("COMMENTO",             "commento",             "text"),
    ("LAVORANTE",            "lavorante",            "integer"),
    ("LAV. SUCC",            "lavorante_successivo", "integer"),
    ("DATA RICONSEGNA",      "data_riconsegna",      "date"),
    ("MAG. GREGGIO",         "stock_mag",            "integer"),
    ("SIGLA DISPOSIZIONE",   "sigla_dispo",          "text"),
    ("BAGNO PREPOSTO",       "bagno_proposto",       "text"),
    ("GRUPPO MACCHINA",      "macchina",             "integer"),
]

FILATO_TINTURIA_COLUMNS: list[tuple[str, str, str]] = [
    ("Articolo", "articolo", "text"),
    ("Titolo",   "titolo",   "text"),
    ("Partita",  "partita",  "text"),
    ("Rocche",   "rocce",    "general"),
    ("Peso",     "peso",     "general"),
    ("تحضير خام", "label",   "text"),
]

# Styling constants: shared with the other table exporters (exporters/excel_styles.py)
from exporters.excel_styles import (
    apply_style, register_style,
    BODY_FONT, CELL_BORDER, HEADER_FILL, HEADER_FONT, NUMBER_FORMAT,
)
GENERAL_FORMAT = "General"
INTEGER_FORMAT = "0"
DATE_FORMAT = "DD/MM/YYYY"
TEXT_FORMAT = "@"   # force Excel to treat cell as text

MAX_COL_WIDTH = 60
MIN_COL_WIDTH = 8
DESCRIPTION_COL_WIDTH = 50
ROW_HEIGHT_WRAPPED = 45  # points for wrapped description rows


# ---------------------------------------------------------------------------
# Exporter
# ---------------------------------------------------------------------------

def _as_integer(value):
    """Blank -> None, numeric (int/float/"72"/"72,0") -> int.  A value that is
    not numeric at all (e.g. a colour code like "A12") is returned unchanged so
    it stays visible as text instead of crashing the whole export."""
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().replace(",", ".")
    try:
        return int(float(text))
    except ValueError:
        return str(value)


def _as_float(value):
    """Same idea for decimal columns."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    try:
        return float(str(value).strip().replace(",", "."))
    except ValueError:
        return str(value)


def write_header(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    columns: list[tuple[str, str, str]],
) -> None:
    """Write and style the header row. Standalone so any exporter can reuse it."""
    for col_idx, (label, _attr, _dtype) in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=col_idx, value=label)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=False
        )
        cell.border = CELL_BORDER


def write_data(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    columns: list[tuple[str, str, str]],
    rows: Sequence[object],
    empty_columns: Collection[str] | None = None,
) -> None:
    """Write all data rows with appropriate formatting, leaving selected empty columns blank."""
    empty_columns = frozenset(empty_columns or ())
    description_col_idx = next(
        (i + 1 for i, (_, attr, _) in enumerate(columns) if attr == "article_description"),
        None,
    )

    # Every distinct style is registered once (see excel_styles.register_style) instead of once per cell.
    workbook = ws.parent
    base = dict(font=BODY_FONT, border=CELL_BORDER)
    left_wrap = register_style(workbook, **base, number_format=TEXT_FORMAT, alignment=Alignment(horizontal="left", vertical="top", wrap_text=True))
    left = register_style(workbook, **base, number_format=TEXT_FORMAT, alignment=Alignment(horizontal="left", vertical="center"))
    integer = register_style(workbook, **base, number_format=INTEGER_FORMAT, alignment=Alignment(horizontal="center", vertical="center"))
    number = register_style(workbook, **base, number_format=NUMBER_FORMAT, alignment=Alignment(horizontal="right", vertical="center"))
    general = register_style(workbook, **base, number_format=GENERAL_FORMAT, alignment=Alignment(horizontal="right", vertical="center"))
    date_real = register_style(workbook, **base, number_format="DD/MM/YYYY", alignment=Alignment(horizontal="center", vertical="center"))
    date_text = register_style(workbook, **base, number_format=TEXT_FORMAT, alignment=Alignment(horizontal="center", vertical="center"))
    font_border_only = register_style(workbook, **base)       # a column type that matches none of the branches below

    for row_idx, order_row in enumerate(rows, start=2):
        for col_idx, (label, attr, dtype) in enumerate(columns, start=1):
            raw_value = None if label in empty_columns else getattr(order_row, attr, "")
            cell = ws.cell(row=row_idx, column=col_idx)

            if dtype == "text":
                cell.value = str(raw_value) if raw_value not in (None, "") else None
                apply_style(cell, left_wrap if col_idx == description_col_idx else left)

            elif dtype == "integer":
                # Excel integer columns may receive values parsed from
                # PDF/Excel text, including a decimal-looking string.
                cell.value = _as_integer(raw_value)
                apply_style(cell, integer)

            elif dtype == "number":
                cell.value = _as_float(raw_value)
                apply_style(cell, number)

            elif dtype == "general":
                cell.value = _as_float(raw_value)
                apply_style(cell, general)

            elif dtype == "date":
                if isinstance(raw_value, datetime):
                    # A real date we generated ourselves (e.g. Ordini
                    # ELVY's CONSEGNA) — write as an actual Excel date.
                    cell.value = raw_value
                    apply_style(cell, date_real)
                else:
                    # Store as text; Excel will display as-is (dates
                    # from PDFs vary too much to parse reliably)
                    cell.value = str(raw_value) if raw_value not in (None, "") else ""
                    apply_style(cell, date_text)

            else:
                apply_style(cell, font_border_only)

        # Taller rows for wrapped description text
        if description_col_idx:
            desc_val = getattr(order_row, "article_description", "")
            if desc_val and "\n" in str(desc_val):
                ws.row_dimensions[row_idx].height = ROW_HEIGHT_WRAPPED


def apply_column_widths(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    columns: list[tuple[str, str, str]],
) -> None:
    """Auto-size each column based on its content. Standalone so any exporter can reuse it."""
    for col_idx, (label, attr, _) in enumerate(columns, start=1):
        col_letter = get_column_letter(col_idx)

        if attr == "article_description":
            ws.column_dimensions[col_letter].width = DESCRIPTION_COL_WIDTH
            continue

        # Measure the widest cell value in this column
        max_width = len(label)
        for row in ws.iter_rows(
            min_row=2, max_row=ws.max_row, min_col=col_idx, max_col=col_idx
        ):
            for cell in row:
                if cell.value is not None:
                    max_width = max(max_width, len(str(cell.value)))

        width = max(MIN_COL_WIDTH, min(max_width + 4, MAX_COL_WIDTH))
        ws.column_dimensions[col_letter].width = width


def freeze_and_filter(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    columns: list[tuple[str, str, str]],
) -> None:
    """Freeze the header row and enable AutoFilter. Standalone so any exporter can reuse it."""
    ws.freeze_panes = "A2"
    last_col = get_column_letter(len(columns))
    ws.auto_filter.ref = f"A1:{last_col}{ws.max_row}"


class _LegacyMethodShims:
    """Thin instance-method wrappers kept so ExcelExporter's existing calls
    (self._write_header(...) etc.) keep working unchanged."""

    def _write_header(self, ws, columns):
        write_header(ws, columns)

    def _write_data(self, ws, columns, rows, empty_columns=None):
        write_data(ws, columns, rows, empty_columns)

    def _apply_column_widths(self, ws, columns):
        apply_column_widths(ws, columns)

    def _freeze_and_filter(self, ws, columns):
        freeze_and_filter(ws, columns)


class ExcelExporter(_LegacyMethodShims):
    """
    Writes a list of :class:`~pdf_parser.OrderRow` objects to an Excel file.

    Usage::

        exporter = ExcelExporter(rows, output_path=Path("output.xlsx"))
        exporter.export()
    """

    def __init__(self, rows: Sequence[OrderRow], output_path: Path,
                 magazino_summary=None, codes_map: dict | None = None, lotti_summary=None,
                 first_bagno: str | None = None,
                 hidden_columns: Mapping[str, Collection[str]] | None = None,
                 machine_totals: Mapping[int, int] | None = None) -> None:
        self.rows = rows
        # {machine: colours already queued} from the Overview, for CONSEGNA (calculate.consegna);
        # None = every row today + 14 days.
        self.machine_totals = machine_totals
        # {sheet title: labels} switched off in the column picker; nothing hidden by default.
        self.hidden_columns = hidden_columns or {}
        # The raw-yarn batches assigned by the last export(), so a caller can write the
        # Filato file from them without reading the sheet back (that sheet may have lost columns).
        self.raw_yarn_matches: list | None = None
        self.output_path = output_path
        self.magazino_summary = magazino_summary
        self.lotti_summary = lotti_summary
        self.codes_map = codes_map
        # "First bagno" for the Ordini ELVY sheet's BAGNO PREPOSTO column
        # (None / "" = leave it blank).  See calculate.bagno.
        self.first_bagno = first_bagno

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def export(self) -> None:
        """Build and save the Excel workbook."""
        logger.info("Exporting %d rows → %s", len(self.rows), self.output_path.name)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Purchase Orders"
        ws.sheet_view.rightToLeft = False

        order_choice = self.hidden_columns.get("Purchase Orders")
        order_columns = pick_columns(COLUMNS, order_choice)
        self._write_header(ws, order_columns)
        self._write_data(ws, order_columns, self.rows, getattr(order_choice, "empty", ()))
        self._apply_column_widths(ws, order_columns)
        self._freeze_and_filter(ws, order_columns)

        ordini_rows = build_ordini_elvy_rows(list(self.rows), first_bagno=self.first_bagno,
                                            machine_totals=self.machine_totals)

        raw_yarn_matches = None
        if self.magazino_summary is not None and not self.magazino_summary.empty:
            # By the customer's lot first (needs Lotti), then by article; what neither finds
            # keeps "PG-X(<lot>)" / "PG-X" in its Commento.
            raw_yarn_matches = match_raw_yarn(
                ordini_rows, self.magazino_summary, self.codes_map, lotti_summary=self.lotti_summary,
            )
            logger.info("Raw yarn matched: %d batch(es) assigned", len(raw_yarn_matches))
        self.raw_yarn_matches = raw_yarn_matches

        ordini_choice = self.hidden_columns.get("Ordini ELVY")
        ordini_columns = pick_columns(ORDINI_ELVY_COLUMNS, ordini_choice)
        ws2 = wb.create_sheet("Ordini ELVY")
        ws2.sheet_view.rightToLeft = False
        self._write_header(ws2, ordini_columns)
        self._write_data(ws2, ordini_columns, ordini_rows, getattr(ordini_choice, "empty", ()))
        self._apply_column_widths(ws2, ordini_columns)
        self._freeze_and_filter(ws2, ordini_columns)

        if raw_yarn_matches is not None:
            filato_choice = self.hidden_columns.get("Filato x Tinturia")
            filato_columns = pick_columns(FILATO_TINTURIA_COLUMNS, filato_choice)
            ws3 = wb.create_sheet("Filato x Tinturia")
            ws3.sheet_view.rightToLeft = False
            self._write_header(ws3, filato_columns)
            self._write_data(ws3, filato_columns, raw_yarn_matches, getattr(filato_choice, "empty", ()))
            self._apply_column_widths(ws3, filato_columns)
            self._freeze_and_filter(ws3, filato_columns)

            label_col_idx = next(
                (i + 1 for i, (_, attr, _) in enumerate(filato_columns) if attr == "label"), None
            )
            if label_col_idx:
                bold_label_font = Font(bold=True, name="Calibri", size=11)
                for row in ws3.iter_rows(min_row=2, max_row=ws3.max_row,
                                          min_col=label_col_idx, max_col=label_col_idx):
                    for cell in row:
                        cell.font = bold_label_font
                        cell.alignment = Alignment(horizontal="center", vertical="center")

        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        safe_save_workbook(wb, self.output_path, keep_backup=False)
        logger.info("Export completed: %s", self.output_path)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
