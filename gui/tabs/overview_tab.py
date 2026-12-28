"""
overview_tab.py — Overview dashboard.

Read-only cross-tab summary, built entirely from data the app already has
in memory — nothing new to upload. Current sources:

  • Situazione Generale (situazione_tab.current_df) — columns include
    cliente, colore, titolo, partita, rocche, comment, new_comment.
      - "comment" starting with "PG-X"        -> yarn shortage (Filato)
      - "new_comment" containing "pronto da
         spedire"                              -> ready to ship, not yet
                                                   marked as shipped
                                                   (no Data Uscita yet, i.e.
                                                   no exit document made)
      - "new_comment" IN MACC. / PROD.         -> dyeing ticket, checked against
                                                   active and queued Machine Timeline
                                                   bagni; blank values are flagged
                                                   as Check.
  • Prezzi (prezzi_tab._validation_issues) — Listini validation notices,
    shown separately from price anomalies calculated from Situazione Generale.

There's no historical/time-series table in situazione_db.py (partita_state
only tracks current state, not day-by-day snapshots), so the charts here
are current-snapshot breakdowns (by client / status) rather than true
trend-over-time lines. If a history table gets added later this can grow
a real trend chart on top of it.

Auto-refreshes when the tab is shown (call `on_shown()` from the notebook's
<<NotebookTabChanged>> handler) and has a manual Refresh button too.

Every Treeview on this page can export exactly what it's showing (after
search/filter) to an .xlsx file — right-click a row, or use the "Export to
Excel" button above each table. `export_treeview_to_excel()` is a small,
tree-agnostic helper: it only reads `tree["columns"]`, `tree.heading()`
and `tree.get_children()`, so it can be reused as-is on any other
ttk.Treeview in the app, not just the ones built here.
"""
from __future__ import annotations
from utility import auth
from utility.excel_io import safe_save_workbook

import tkinter as tk
import threading
from tkinter import filedialog, messagebox, ttk
import re
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import openpyxl
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from utility.utils import load_settings, parse_number, bind_escape_to_close, keep_window_on_top
from utility import notifications
import calculate.situazione as business_logic
from calculate import machine_timeline
from utility.ui_thread import post_to_ui
from gui.tree_fit import TableModel, debounced, fit_columns
from gui.tabs.situazione_tab import COLUMN_SPEC
from utility.utils import logger


# How often an open machine table looks for colours whose dyeing has just ended (they leave the table).
MACHINE_WINDOW_TICK_MS = 20_000


def _focus_entry_when_ready(window: tk.Toplevel, entry: ttk.Entry) -> None:
    """Raise a popup and force keyboard focus into its search field."""
    def focus_entry() -> None:
        try:
            if window.winfo_exists() and entry.winfo_exists() and entry.winfo_ismapped():
                window.deiconify()
                window.lift()
                window.focus_force()
                entry.focus_force()
                entry.icursor(tk.END)
        except tk.TclError:
            pass

    # A Toplevel can still be unmapped during its first idle callback on
    # Windows.  Retry shortly afterwards so both card tickets and machine
    # schedules consistently accept typing as soon as they appear.
    window.after_idle(focus_entry)
    window.after(75, focus_entry)


ARTICOLO_CLIENT_LABELS = {"G130": "Elvy", "G170": "Kamal"}
READY_MARK = "pronto da spedire"
SHORTAGE_MARK = "PG-X"
DELIVERY_ALERT_DAYS = 3
QUALITY_READY_CODES = {"AA", "AC", "AU", "AT"}
HEADERS_IT = {
    "cliente": "Cliente", "colore": "Colore", "titolo": "Titolo",
    "articolo": "Articolo", "codice": "Codice", "ordine": "Ordine",
    "riga": "Riga", "data": "Data", "consegna": "Consegna",
    "delivery_date": "Delivery Date",
    "partita": "Partita", "rocche": "Rocche", "mc": "M/C",
    "partita_colore": "Partita Col.",
    "comment": "Commento", "raw_yarn_match": "Filato Disponibile",
    "cq": "C.Q", "tinto": "Tinto", "bagno": "Bagno",
    "old_comment": "Vecchio commento", "new_comment": "Nuovo commento",
    "planedate": "PlaneDate", "data_qualita": "Data Qualità",
    "data_uscita": "Data Uscita", "custom": "Controllo",
    "days_in_qc": "Giorni in C.Q",
    "days_to_delivery": "Giorni alla consegna",
    "ritardo_consegna": "Ritardo (gg)",
    "prezzo": "Prezzo Ord.", "prezzo_lisini": "Prezzo Listini", "issue": "Problema",
    "title": "Titolo", "message": "Descrizione", "severity": "Gravità",
    "fase_produzione": "Fase produzione",
    "critical_status": "Stato critico",
}
def price_error_card(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """The rows of the "Errori Prezzo" window and the number on its card.

    The window lists one row per erroneous order/colour line, so the card counts those
    rows.  (Counting distinct colour codes made the card smaller than the list behind it
    whenever one colour appeared on several machines or orders.)
    """
    anomalies = _price_color_anomalies(df)
    return anomalies, len(anomalies)


def _price_color_anomalies(situazione_df: pd.DataFrame) -> pd.DataFrame:
    """Return price anomalies sourced from Situazione Generale."""
    return pd.DataFrame(business_logic.find_price_anomalies(situazione_df))


CHECK_COLUMNS = [
    "cliente", "articolo", "titolo", "codice", "colore", "ordine", "riga",
    "data", "consegna", "partita", "rocche", "mc", "comment", "raw_yarn_match",
    "delivery_date",
    "cq", "tinto", "bagno", "old_comment", "new_comment", "planedate",
    "data_qualita", "data_uscita", "custom", "days_in_qc",
]


# ----------------------------------------------------------------------
# Generic "export any Treeview to Excel" helper — reusable elsewhere.
# ----------------------------------------------------------------------
def treeview_to_dataframe(tree: ttk.Treeview) -> pd.DataFrame:
    """Read a Treeview's current columns/rows (as displayed) into a DataFrame."""
    columns = tree["columns"]
    headers = [str(tree.heading(c)["text"] or c) for c in columns]
    rows = [tree.item(item)["values"] for item in tree.get_children()]
    return pd.DataFrame(rows, columns=headers)


_STRICT_NUMBER = re.compile(r"^-?(?:(?:0|[1-9]\d*)|[1-9]\d{0,2}(?:,\d{3})+)(?:\.(\d+))?$|^-?(?:0|[1-9]\d*),(\d{1,2}|\d{4,})$")


def _strict_number(token) -> tuple[float | int, int, bool] | None:
    """(value, decimals shown, thousands separator shown) when *token* is a number written the way the program shows numbers.

    Only unambiguous forms count: 12, 7.5, 1.250 (a dot is a decimal point: 1.25 shown with 3 decimals), 1,234 / 1,234.5
    (a comma before exactly three digits is a thousands separator) and 3,5 (a decimal comma).  Anything else -- 0070, 1.2.3, M/C 3,
    a code with leading zeros -- is NOT a number: it stays text, so Excel shows exactly what the program showed."""
    text = str(token).strip()
    match = _STRICT_NUMBER.match(text)
    if not match:
        return None
    thousands = "," in text and match.group(2) is None
    if match.group(2) is not None:                       # decimal comma: 3,5
        return float(text.replace(",", ".")), len(match.group(2)), False
    decimals = len(match.group(1) or "")
    value = float(text.replace(",", ""))
    return (int(value) if decimals == 0 and value == int(value) else value), decimals, thousands


def _number_format_for(values) -> str:
    """The Excel number format that shows a numeric column like the program does: same decimals, a thousands separator
    only where the program wrote one."""
    parsed = [_strict_number(v) for v in values if str(v).strip()]
    decimals = max((p[1] for p in parsed if p), default=0)
    thousands = any(p[2] for p in parsed if p)
    return ("#,##0" if thousands else "0") + (("." + "0" * decimals) if decimals else "")


def _infer_column_type_from_values(values) -> str:
    """Classify a column purely from its own data, not its header text:
    all-numeric -> "number", all-date-parseable -> "date", a mix of
    digits and letters/symbols -> "general" (Excel decides per cell,
    which is friendlier than forcing text on something like a Bagno code
    that is mostly digits with the odd letter), anything else -> "text".

    "number" needs every value to be a number the program shows unambiguously (see _strict_number): a column of codes
    such as 0070 or 1.250 stays text instead of becoming 70 or 1250."""
    non_blank = [str(v).strip() for v in values if str(v).strip()]
    if not non_blank:
        return "text"

    if all(_strict_number(v) is not None for v in non_blank):
        return "number"
    if all(re.fullmatch(r"-?[\d.,]+", v) for v in non_blank):
        return "text"                                         # numeric-looking but not a clean number: never guessed
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        parsed_dates = pd.to_datetime(pd.Series(non_blank), errors="coerce", dayfirst=False)
    if parsed_dates.notna().all():
        return "date"
    has_digit = any(any(ch.isdigit() for ch in v) for v in non_blank)
    has_alpha = any(any(ch.isalpha() for ch in v) for v in non_blank)
    return "general" if (has_digit and has_alpha) else "text"


def export_dataframe_typed(df: pd.DataFrame, default_filename: str, parent: tk.Widget | None = None,
                            sheet_title: str = "Export") -> None:
    """Like export_treeview_to_excel, but classifies each column's Excel
    number format from its actual values (see _infer_column_type_from_values)
    instead of guessing from the header text."""
    if df.empty:
        messagebox.showinfo("No Data", "There is no data to export.", parent=parent)
        return
    path = filedialog.asksaveasfilename(
        parent=parent,
        title="Export to Excel",
        defaultextension=".xlsx",
        filetypes=[("Excel files", "*.xlsx")],
        initialfile=default_filename,
    )
    if not path:
        return
    try:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = sheet_title
        ws.append(list(df.columns))
        header_fills = {"date": "70AD47", "number": "5B9BD5", "general": "A5A5A5", "text": "ED7D31"}
        column_types = [_infer_column_type_from_values(df[col].tolist()) for col in df.columns]
        for row in df.itertuples(index=False, name=None):
            values = []
            for value, kind in zip(row, column_types):
                if value is None or (isinstance(value, float) and pd.isna(value)) or str(value).strip() == "":
                    values.append(None)
                elif kind == "date":
                    parsed = pd.to_datetime(value, errors="coerce")
                    values.append(str(value) if pd.isna(parsed) else parsed.strftime("%d/%m/%Y"))
                elif kind == "number":
                    parsed = _strict_number(value)
                    values.append(parsed[0] if parsed is not None else str(value))
                else:
                    values.append(str(value))
            ws.append(values)
        number_formats = {col: _number_format_for(df[col].tolist()) for col, kind in zip(df.columns, column_types) if kind == "number"}
        for index, (col, kind) in enumerate(zip(df.columns, column_types), start=1):
            letter = get_column_letter(index)
            header_cell = ws.cell(row=1, column=index)
            header_cell.font = openpyxl.styles.Font(color="FFFFFF", bold=True)
            header_cell.fill = openpyxl.styles.PatternFill("solid", fgColor=header_fills[kind])
            header_cell.alignment = openpyxl.styles.Alignment(horizontal="center")
            if kind == "date":
                # Exported as text on purpose: Excel can otherwise reinterpret
                # day/month order based on the computer's locale.
                for cell in ws[letter][1:]:
                    cell.number_format = "@"
            elif kind == "number":
                for cell in ws[letter][1:]:
                    cell.number_format = number_formats[col]
            elif kind == "general":
                for cell in ws[letter][1:]:
                    cell.number_format = "General"
            max_len = max(
                [len(str(col))]
                + [len(str(ws.cell(row=r, column=index).value or "")) for r in range(2, ws.max_row + 1)]
            )
            ws.column_dimensions[letter].width = max(10, min(45, max_len + 2))
        last_col = get_column_letter(ws.max_column)
        last_row = ws.max_row
        table = Table(displayName="TypedExport", ref=f"A1:{last_col}{last_row}")
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium2", showFirstColumn=False, showLastColumn=False,
            showRowStripes=True, showColumnStripes=False,
        )
        ws.add_table(table)
        ws.freeze_panes = "A2"
        safe_save_workbook(wb, path)
        wb.close()
    except Exception as exc:  # noqa: BLE001
        messagebox.showerror("Export Failed", str(exc), parent=parent)
        return
    messagebox.showinfo("Export Completed", f"Exported to:\n{path}", parent=parent)


def export_treeview_to_excel(tree: ttk.Treeview, default_filename: str, parent: tk.Widget | None = None) -> None:
    """Export a Treeview's currently displayed rows/columns to a new .xlsx file."""
    df = treeview_to_dataframe(tree)
    if df.empty:
        messagebox.showinfo("No Data", "There is no data to export.", parent=parent)
        return
    path = filedialog.asksaveasfilename(
        parent=parent,
        title="Export to Excel",
        defaultextension=".xlsx",
        filetypes=[("Excel files", "*.xlsx")],
        initialfile=default_filename,
    )
    if not path:
        return
    try:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Overview"
        _write_typed_excel_table(ws, df)
        ws.freeze_panes = "A2"
        safe_save_workbook(wb, path)
        wb.close()
    except Exception as exc:  # noqa: BLE001
        messagebox.showerror("Export Failed", str(exc), parent=parent)
        return
    messagebox.showinfo("Export Completed", f"Exported to:\n{path}", parent=parent)


def export_dataframe_fast(df: pd.DataFrame, default_filename: str, parent: tk.Widget | None = None,
                          sheet_title: str = "Export") -> None:
    """Fast background export for larger reports; the UI thread only opens the dialog."""
    if df.empty:
        messagebox.showinfo("No Data", "There is no data to export.", parent=parent)
        return
    path = filedialog.asksaveasfilename(
        parent=parent,
        title="Export to Excel", defaultextension=".xlsx",
        filetypes=[("Excel files", "*.xlsx")], initialfile=default_filename,
    )
    if not path:
        return
    snapshot = df.copy()

    def worker():
        """Worker: write the table behind a dashboard card to the Excel file (pandas, one pass) and report success or the error."""
        error = None
        try:
            # pandas/openpyxl writes the report in one pass and avoids the
            # per-cell type inference/format loop used by the detailed export.
            snapshot.to_excel(path, index=False, sheet_name=sheet_title[:31])
        except Exception as exc:  # noqa: BLE001
            error = str(exc)

        def done():
            if error:
                messagebox.showerror("Export Failed", error, parent=parent)
            else:
                messagebox.showinfo("Export Completed", f"Exported to:\n{path}", parent=parent)
        if parent is not None:
            post_to_ui(parent, done)      # copes with a parent that no longer exists; winfo_exists() must not run in a worker thread

    threading.Thread(target=worker, name="planning-excel-export", daemon=True).start()


def _write_typed_excel_table(ws, df: pd.DataFrame) -> None:
    """Write an Overview export with typed cells, styling and Excel filters."""
    ws.append(list(df.columns))

    date_headers = {"data", "consegna", "data qualità", "data uscita", "planedate"}
    number_headers = {
        "ordine", "riga", "rocche", "m/c",
        "giorni in c.q", "giorni alla consegna", "extra %",
    }
    general_headers = {"cliente", "codice", "partita", "titolo", "colore"}
    header_fills = {
        "date": "70AD47",    # green
        "number": "5B9BD5",  # blue
        "general": "A5A5A5",  # gray
        "text": "ED7D31",    # orange
    }

    column_types = []
    for col in df.columns:
        header = str(col).strip().casefold()
        if header in date_headers or "data" in header or "date" in header:
            column_types.append("date")
        elif header in general_headers:
            column_types.append("general")
        elif header in number_headers or "giorni" in header:
            column_types.append("number")
        else:
            column_types.append("text")

    for row in df.itertuples(index=False, name=None):
        values = []
        for value, kind in zip(row, column_types):
            if value is None or (isinstance(value, float) and pd.isna(value)):
                values.append(None)
            elif kind == "date":
                parsed = pd.to_datetime(value, errors="coerce")
                values.append(
                    str(value) if pd.isna(parsed) else parsed.strftime("%d/%m/%Y")
                )
            elif kind == "number":
                parsed = parse_number(value)
                values.append(parsed if parsed is not None else str(value))
            else:
                values.append(str(value))
        ws.append(values)

    for index, (col, kind) in enumerate(zip(df.columns, column_types), start=1):
        letter = get_column_letter(index)
        header_cell = ws.cell(row=1, column=index)
        header_cell.font = openpyxl.styles.Font(color="FFFFFF", bold=True)
        header_cell.fill = openpyxl.styles.PatternFill(
            "solid", fgColor=header_fills[kind]
        )
        header_cell.alignment = openpyxl.styles.Alignment(horizontal="center")
        if kind == "date":
            # Dates are exported as text deliberately. Excel otherwise may
            # reinterpret the day/month order using the computer locale.
            for cell in ws[letter][1:]:
                cell.number_format = "@"
        elif kind == "number":
            for cell in ws[letter][1:]:
                # Overview quantities and identifiers are whole numbers:
                # show 6, not 6.00, while keeping the cells numeric.
                cell.number_format = "#,##0"
        max_len = max(
            [len(str(col))]
            + [len(str(ws.cell(row=row, column=index).value or "")) for row in range(2, ws.max_row + 1)]
        )
        ws.column_dimensions[letter].width = max(10, min(45, max_len + 2))

    last_col = get_column_letter(ws.max_column)
    last_row = ws.max_row
    table = Table(displayName="OverviewExport", ref=f"A1:{last_col}{last_row}")
    table.tableStyleInfo = TableStyleInfo(
        name="TableStyleMedium2", showFirstColumn=False, showLastColumn=False,
        showRowStripes=True, showColumnStripes=False,
    )
    ws.add_table(table)


def attach_excel_export(tree: ttk.Treeview, default_filename: str) -> None:
    """Right-click on any row of *tree* -> "Export to Excel"."""
    menu = tk.Menu(tree, tearoff=0)
    menu.add_command(
        label="📤 Export to Excel",
        command=lambda: export_treeview_to_excel(tree, default_filename, parent=tree),
    )

    def _popup(event):
        row_id = tree.identify_row(event.y)
        if row_id:
            tree.selection_set(row_id)
        menu.tk_popup(event.x_root, event.y_root)

    tree.bind("<Button-3>", _popup)


def _format_display_dates(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Format report dates for people while keeping blanks blank."""
    result = df.copy()
    for column in columns:
        if column not in result.columns:
            continue
        original = result[column].fillna("").astype(str)
        parsed = pd.to_datetime(result[column], errors="coerce", dayfirst=False)
        formatted = parsed.dt.strftime("%d/%m/%Y")
        result[column] = formatted.where(parsed.notna(), original)
    return result


def _delivery_due_within_days(delivery_dates: pd.Series, days: int, today=None) -> pd.Series:
    """Select delivery dates from today through the requested number of days."""
    dates = pd.to_datetime(delivery_dates, errors="coerce").dt.normalize()
    start = pd.Timestamp.now().normalize() if today is None else pd.Timestamp(today).normalize()
    end = start + timedelta(days=days)
    return dates.notna() & dates.ge(start) & dates.le(end)


def build_critical_delivery_colors(
    df: pd.DataFrame, today=None, soon_days: int = DELIVERY_ALERT_DAYS,
) -> pd.DataFrame:
    """Build the concise list of overdue and near-due colours with remaining quantity."""
    columns = [
        "cliente", "codice", "colore", "ordine", "riga", "rocche", "delivery_date",
        "days_to_delivery", "fase_produzione", "bagno", "mc", "critical_status",
    ]
    if df is None or df.empty:
        return pd.DataFrame(columns=columns)
    frame = df.copy()
    is_elvy = frame.get("cliente", pd.Series("", index=frame.index)).astype(str).str.upper().isin(
        {"ELVY", "3009", "3009.0"}
    )
    derived = pd.to_datetime(
        frame.get("delivery_date", pd.Series(index=frame.index)), format="mixed", errors="coerce"
    )
    original = pd.to_datetime(
        frame.get("consegna", pd.Series(index=frame.index)), format="mixed", errors="coerce"
    )
    due = original.where(~is_elvy, derived)
    today_ts = pd.Timestamp.now().normalize() if today is None else pd.Timestamp(today).normalize()
    status = frame.get("new_comment", pd.Series("", index=frame.index)).fillna("").astype(str).str.strip().str.casefold()
    exit_date = pd.to_datetime(
        frame.get("data_uscita", pd.Series(index=frame.index)), format="mixed", errors="coerce"
    )
    not_shipped = ~status.eq("spedita") & exit_date.isna()
    remaining = frame.get("rocche", pd.Series(index=frame.index)).map(parse_number)
    has_remaining = remaining.notna() & remaining.gt(0)
    mask = due.notna() & due.le(today_ts + pd.Timedelta(days=soon_days)) & not_shipped & has_remaining
    result = frame.loc[mask].copy()
    if result.empty:
        return pd.DataFrame(columns=columns)
    result["days_to_delivery"] = (due.loc[mask] - today_ts).dt.days
    result["delivery_date"] = due.loc[mask].dt.strftime("%d/%m/%Y")
    result["rocche"] = remaining.loc[mask]
    result["fase_produzione"] = result.get(
        "new_comment", pd.Series("", index=result.index)
    ).fillna("").astype(str).str.strip()
    result["bagno"] = result.get(
        "bagno", pd.Series("", index=result.index)
    ).fillna("").astype(str).str.strip()
    result["mc"] = result.get(
        "mc", pd.Series("", index=result.index)
    ).fillna("").astype(str).str.strip()
    result["critical_status"] = result["days_to_delivery"].map(
        lambda days: "LATE" if int(days) < 0 else "NEAR"
    )
    return result.sort_values("days_to_delivery", ascending=True)


DYEING_TICKET_COLUMNS = [
    "cliente", "articolo", "titolo", "codice", "colore", "ordine", "riga",
    "partita", "rocche", "mc", "bagno", "new_comment",
]


def build_dyeing_ticket_frame(
    situation_df: pd.DataFrame, timeline_blocks: pd.DataFrame,
) -> pd.DataFrame:
    """Keep active dyeing statuses, route completed Bagni to QC, and flag unmatched rows."""
    if situation_df is None or situation_df.empty:
        return pd.DataFrame(columns=DYEING_TICKET_COLUMNS)

    timeline_statuses: dict[str, set[str]] = {}
    if (
        isinstance(timeline_blocks, pd.DataFrame)
        and {"bagno", "status"}.issubset(timeline_blocks.columns)
    ):
        for bagno, status in zip(timeline_blocks["bagno"], timeline_blocks["status"]):
            key = business_logic.bagno_key(bagno)
            if key:
                timeline_statuses.setdefault(key, set()).add(
                    "" if pd.isna(status) else str(status).strip().casefold()
                )

    comments = situation_df.get(
        "new_comment", pd.Series("", index=situation_df.index)
    ).fillna("").astype(str).str.strip()
    rows = []
    for (_, row), status in zip(situation_df.iterrows(), comments.tolist()):
        normalized_status = status.casefold()
        missing_status = not normalized_status or normalized_status == "nan"
        is_dyeing = normalized_status == "in macc." or normalized_status.startswith("prod.")
        if not (missing_status or is_dyeing):
            continue

        bagno = business_logic.bagno_key(row.get("bagno"))
        statuses = timeline_statuses.get(bagno, set())
        timeline_active = bool(statuses & {"running", "queued"})
        if is_dyeing and "done" in statuses and not timeline_active:
            continue
        record = row.to_dict()
        record["new_comment"] = (
            "Check" if missing_status or not timeline_active else status
        )
        rows.append(record)

    return pd.DataFrame(rows).reindex(columns=DYEING_TICKET_COLUMNS, fill_value="")


def _partita_keys(frame: pd.DataFrame) -> set[str]:
    if frame is None or frame.empty or "partita" not in frame.columns:
        return set()
    values = frame["partita"].fillna("").astype(str).str.strip()
    return set(values[values.ne("")])


def _partita_count(frame: pd.DataFrame) -> int:
    return len(_partita_keys(frame))


def _without_partite(frame: pd.DataFrame, excluded: set[str]) -> pd.DataFrame:
    if frame.empty or not excluded or "partita" not in frame.columns:
        return frame
    values = frame["partita"].fillna("").astype(str).str.strip()
    return frame.loc[~values.isin(excluded)].copy()


def build_overview_partita_tickets(
    situation_df: pd.DataFrame, copertura_df: pd.DataFrame, now=None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Partition Situation Partite into ready, yarn, QC, and dyeing tickets."""
    if situation_df is None or situation_df.empty:
        empty = pd.DataFrame() if situation_df is None else situation_df.iloc[0:0].copy()
        return empty.copy(), empty.copy(), empty.copy(), pd.DataFrame(columns=DYEING_TICKET_COLUMNS)

    current = datetime.now() if now is None else now
    comments = situation_df.get(
        "new_comment", pd.Series("", index=situation_df.index)
    ).fillna("").astype(str).str.strip().str.casefold()
    missing_status = comments.eq("") | comments.eq("nan")
    comment_text = situation_df.get(
        "comment", pd.Series("", index=situation_df.index)
    ).fillna("").astype(str)

    cq_ready = situation_df.get(
        "cq", pd.Series("", index=situation_df.index)
    ).astype(str).str.strip().str.upper().isin(QUALITY_READY_CODES)
    quality_dates = pd.to_datetime(
        situation_df.get("data_qualita", pd.Series(index=situation_df.index)), errors="coerce"
    )
    today = pd.Timestamp(current)
    if today.tzinfo is not None:
        today = pd.Timestamp(today.to_pydatetime().astimezone().replace(tzinfo=None))
    quality_older_than_3_days = quality_dates.notna() & (
        (today.normalize() - quality_dates.dt.normalize()).dt.days > 3
    )
    no_invoice = pd.to_datetime(
        situation_df.get("data_uscita", pd.Series(index=situation_df.index)), errors="coerce"
    ).isna()
    ready_candidate = situation_df.loc[
        (comments.eq("pronto da spedire") | (cq_ready & quality_older_than_3_days))
        & no_invoice
    ].copy()

    completed = business_logic.completed_bagno_keys(copertura_df, current)
    qc_candidate = business_logic.build_qc_queue(situation_df, completed)

    pgx_comment = comment_text.str.contains(SHORTAGE_MARK, case=False, regex=False, na=False)
    downstream_status = (
        comments.isin({"pronto da spedire", "c.q", "spedita", "in macc."})
        | comments.str.startswith("prod.")
    )
    shortage_candidate = situation_df.loc[
        (pgx_comment | comments.eq("filato")) & ~missing_status & ~downstream_status
    ].copy()

    timeline_blocks = machine_timeline.build_blocks(
        situation_df, copertura_df, now=current
    )
    dyeing_candidate = build_dyeing_ticket_frame(situation_df, timeline_blocks)

    qc_partite = _partita_keys(qc_candidate)
    ready_df = _without_partite(ready_candidate, qc_partite)
    ready_partite = _partita_keys(ready_df)
    shortage_df = _without_partite(shortage_candidate, qc_partite | ready_partite)
    shortage_partite = _partita_keys(shortage_df)
    dyeing_df = _without_partite(
        dyeing_candidate, qc_partite | ready_partite | shortage_partite
    )
    assigned = qc_partite | ready_partite | shortage_partite | _partita_keys(dyeing_df)

    partita_values = situation_df.get(
        "partita", pd.Series("", index=situation_df.index)
    ).fillna("").astype(str).str.strip()
    unassigned = situation_df.loc[partita_values.ne("") & ~partita_values.isin(assigned)]
    if not unassigned.empty:
        logger.warning(
            "Overview: %d unclassified Partita row(s) flagged as Check in Da Tingere",
            _partita_count(unassigned),
        )
        fallback = unassigned.reindex(columns=DYEING_TICKET_COLUMNS, fill_value="").copy()
        fallback["new_comment"] = "Check"
        dyeing_df = pd.concat([dyeing_df, fallback], ignore_index=True)

    return ready_df, shortage_df, qc_candidate, dyeing_df


class OverviewTab(ttk.Frame):
    """Dashboard: KPI cards + charts + detail lists, all read-only."""

    AUTO_REFRESH_MS = 5000
    CARD_GRID_COLUMNS = 20

    def __init__(self, master, situazione_tab, magazino_tab, biglietti_tab=None, prezzi_tab=None, save_prefs=None, prefs=None, on_shared_cache_changed=None, settimana_tab=None, ensure_heavy_tabs=None, on_data_synced=None):
        """Create the Overview page, holding the other pages it summarises and synchronises (Situazione, Magazino, Create, Prezzi, weekly), then build the dashboard."""
        super().__init__(master)
        self.situazione_tab = situazione_tab
        self.magazino_tab = magazino_tab
        self.biglietti_tab = biglietti_tab
        self.prezzi_tab = prezzi_tab
        self.settimana_tab = settimana_tab
        self._save_prefs = save_prefs
        self._prefs = prefs or {}
        self._on_shared_cache_changed = on_shared_cache_changed
        self._on_data_synced = on_data_synced
        self._ensure_heavy_tabs = ensure_heavy_tabs
        p_dir = self._prefs.get("master_data_dir")
        self._data_folder = Path(p_dir) if p_dir and Path(p_dir).is_dir() else None

        self._data_signature = None
        self._auto_refresh_id = None
        self._machine_schedule = None
        self._machine_schedule_signature = None
        self._finished_signature = None       # which colours had finished when the dashboard was last drawn
        saved_produzione_folder = self._prefs.get("produzione_folder")
        from parsers.prod_lookup import load_prod_cache
        prod_cache = load_prod_cache()
        if prod_cache.get("source_path") or prod_cache.get("source_folder"):
            saved_produzione_folder = (prod_cache.get("source_folder")
                                       or prod_cache.get("source_path", ""))
        self._produzione_folder = Path(saved_produzione_folder) if saved_produzione_folder else None
        if self._produzione_folder and not self._produzione_folder.exists():
            self._produzione_folder = None
        self._build_ui()
        self.refresh(force=True)
        self._schedule_auto_refresh()

    # ------------------------------------------------------------------
    # UI scaffolding
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        """Build the dashboard: the ttk styles for cards and tables, the header with the
        sync button and status, and the frames that _render fills with cards and tables.
        """
        style = ttk.Style(self)
        style.configure("Overview.Card.TFrame", background="#ffffff", relief="solid", borderwidth=1)
        style.configure("Overview.CardTitle.TLabel", background="#ffffff", foreground="#526173",
                        font=("Segoe UI", 10, "bold"))
        style.configure("Overview.CardValue.TLabel", background="#ffffff", foreground="#16324f",
                        font=("Segoe UI", 20, "bold"))
        style.configure("Overview.Table.TLabelframe", background="#ffffff", borderwidth=1, relief="solid")
        style.configure("Overview.Table.TLabelframe.Label", background="#ffffff", foreground="#16324f",
                        font=("Segoe UI", 10, "bold"))
        style.configure("Overview.Treeview", background="#ffffff", fieldbackground="#ffffff",
                        foreground="#25364d", rowheight=25, font=("Segoe UI", 9))
        style.configure("Overview.Treeview.Heading", background="#16324f", foreground="#ffffff",
                        font=("Segoe UI", 9, "bold"), padding=(6, 4))
        style.map("Overview.Treeview", background=[("selected", "#2f80ed")],
                  foreground=[("selected", "#ffffff")])
        style.configure("Overview.AlertCard.TFrame", background="#fff7ed", relief="solid", borderwidth=1)
        style.configure("Overview.AlertCardTitle.TLabel", background="#fff7ed", foreground="#c2410c",
                        font=("Segoe UI", 10, "bold"))
        style.configure("Overview.AlertCardValue.TLabel", background="#fff7ed", foreground="#9a3412",
                        font=("Segoe UI", 20, "bold"))
        style.configure("Overview.DangerCardValue.TLabel", background="#fff7ed", foreground="#c62828",
                font=("Segoe UI", 20, "bold"))
        style.configure(
            "Overview.DangerBorderCard.TFrame", background="#fff7ed", relief="flat",
            borderwidth=1, bordercolor="#ef4444", lightcolor="#fff7ed", darkcolor="#fff7ed",
        )
        style.configure(
            "Overview.CriticalCard.TFrame", background="#fee2e2", relief="solid",
            borderwidth=1, bordercolor="#ef4444", lightcolor="#fee2e2", darkcolor="#fee2e2",
        )
        style.configure(
            "Overview.CriticalCardTitle.TLabel", background="#fee2e2", foreground="#991b1b",
            font=("Segoe UI", 10, "bold"),
        )
        style.configure(
            "Overview.CriticalCardValue.TLabel", background="#fee2e2", foreground="#b91c1c",
            font=("Segoe UI", 20, "bold"),
        )

        toolbar = ttk.Frame(self)
        toolbar.pack(side="top", fill="x", padx=12, pady=(10, 4))
        ttk.Label(
            toolbar, text="📊  Operations Overview", foreground="#0f172a",
            font=("Segoe UI", 14, "bold")
        ).pack(side="left")
        self._lbl_updated = ttk.Label(toolbar, text="", foreground="#64748b", font=("Segoe UI", 9))
        self._lbl_updated.pack(side="right")

        outer = ttk.Frame(self)
        outer.pack(side="top", fill="both", expand=True, padx=8, pady=(0, 8))

        # tk.Canvas needs an explicit bg -- otherwise it can default to pure
        # white, which stands out as a harsh blank rectangle against the
        # ttk theme's own real frame background the moment the scrollable
        # content is shorter than the canvas's visible area (exactly what
        # happens here: cards are much shorter than the old static tables
        # were). Reading the theme's actual background at runtime (instead
        # of a hardcoded guess like "#f8fafc") means this never drifts out
        # of sync with it again, on any theme/OS.
        theme_bg = ttk.Style(self).lookup("TFrame", "background") or self.cget("background")
        canvas = tk.Canvas(outer, highlightthickness=0, bg=theme_bg)
        vsb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        canvas.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self._body = ttk.Frame(canvas, padding=(8, 4))
        self._body.columnconfigure(0, weight=1)
        body_window = canvas.create_window((0, 0), window=self._body, anchor="nw")

        def _on_body_configure(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def _on_canvas_configure(event):
            canvas.itemconfig(body_window, width=event.width)
            # Stretch the body to at least the canvas's own visible height
            # (never shrink it below its natural content height) so short
            # content still fills the visible area in the theme's real
            # background color above, rather than leaving a flat,
            # differently-colored rectangle below it.
            canvas.itemconfig(body_window, height=max(event.height, self._body.winfo_reqheight()))

        self._body.bind("<Configure>", _on_body_configure)
        canvas.bind("<Configure>", _on_canvas_configure)

        def _on_mousewheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        canvas.bind_all("<MouseWheel>", _on_mousewheel, add="+")

        # ── Master Data Synchronization Card ──
        sync_frame = ttk.LabelFrame(self._body, text=" 📂 Master Data Synchronization (Update All Data) ", padding=(10, 5))
        sync_frame.pack(side="top", fill="x", padx=4, pady=(2, 4))
        sync_frame.columnconfigure(0, weight=0)
        sync_frame.columnconfigure(1, weight=1)
        sync_frame.columnconfigure(2, weight=0)

        folder_text = str(self._data_folder) if self._data_folder else "No master data folder selected"
        folder_color = "#111827" if self._data_folder else "grey"
        self._lbl_folder = ttk.Label(sync_frame, text=folder_text, foreground=folder_color, anchor="w")
        self._lbl_folder.grid(row=0, column=1, sticky="ew", padx=(12, 12), pady=2)

        production_text = (
            str(self._produzione_folder) if self._produzione_folder
            else "No PRODUZIONE file or folder selected"
        )
        production_color = "#111827" if self._produzione_folder else "grey"
        self._lbl_produzione_folder = ttk.Label(sync_frame, text=production_text, foreground=production_color, anchor="w")
        self._lbl_produzione_folder.grid(row=1, column=1, sticky="ew", padx=(12, 12), pady=2)

        ttk.Button(
            sync_frame, text="📅  Upload PRODUZIONE Folder...",
            command=self._on_choose_produzione_folder, width=30,
        ).grid(row=1, column=0, sticky="ew", padx=3, pady=2)
        ttk.Button(
            sync_frame, text="📂  Upload All Data from Folder...",
            command=self._on_choose_data_folder, width=30,
        ).grid(row=0, column=0, sticky="ew", padx=3, pady=2)

        self._btn_sync = ttk.Button(sync_frame, text="🔄  Update All Data", command=self._on_sync_all_data, width=22)
        self._btn_sync.grid(row=0, column=2, rowspan=2, sticky="nsew", padx=(8, 3), pady=2)

        sec_row = ttk.Frame(sync_frame)
        sec_row.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(2, 0))
        sec_row.columnconfigure(0, weight=1)

        self._lbl_sync_status = ttk.Label(sec_row, text="● Ready to sync", foreground="#2E7D32", font=("Segoe UI", 9))
        self._lbl_sync_status.grid(row=0, column=1, sticky="e", padx=(10, 0))

        self._cards_frame = ttk.Frame(self._body, padding=(0, 2))
        self._cards_frame.pack(side="top", fill="x", padx=2, pady=(2, 8))
        for column in range(self.CARD_GRID_COLUMNS):
            self._cards_frame.columnconfigure(column, weight=1, uniform="overview_card")

        self._tables_frame = ttk.Frame(self._body, padding=(0, 2))
        self._table_count = 0

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    @auth.requires("can_import_data")
    def _on_choose_produzione_folder(self) -> None:
        folder = filedialog.askdirectory(parent=self, title="Select folder containing monthly PRODUZIONE files")
        if not folder:
            return
        self._produzione_folder = Path(folder).expanduser().resolve()
        from parsers.prod_lookup import save_prod_folder
        save_prod_folder(self._produzione_folder)
        self._lbl_produzione_folder.config(text=str(self._produzione_folder), foreground="#111827")
        self._prefs["produzione_folder"] = str(self._produzione_folder)
        if self._save_prefs:
            self._save_prefs(produzione_folder=str(self._produzione_folder))
        self._lbl_sync_status.config(text="● Folders selected — press Update All Data", foreground="#1565C0")

    def refresh_produzione_path(self) -> None:
        """Show the PRODUZIONE folder or file last uploaded, whichever page or button uploaded it."""
        from parsers.prod_lookup import load_prod_cache
        cache = load_prod_cache()
        shared = cache.get("source_folder") or cache.get("source_path")
        label = getattr(self, "_lbl_produzione_folder", None)
        if not shared or label is None or not Path(shared).exists():
            return
        self._produzione_folder = Path(shared)
        label.config(text=str(self._produzione_folder), foreground="#111827")

    def on_shown(self) -> None:
        """Call this when the tab becomes visible — keeps it auto-fresh."""
        self.refresh_produzione_path()
        self._schedule_auto_refresh()
        if self._data_signature != self._current_data_signature():
            self.refresh()

    def _schedule_auto_refresh(self) -> None:
        if self._auto_refresh_id is None and self.winfo_exists():
            self._auto_refresh_id = self.after(self.AUTO_REFRESH_MS, self._auto_refresh_tick)

    def _auto_refresh_tick(self) -> None:
        self._auto_refresh_id = None
        if not self.winfo_exists():
            return
        # Do not touch the Treeviews while the user is on another page.
        if self.winfo_ismapped() and self._data_signature != self._current_data_signature():
            self.refresh()
        elif self.winfo_ismapped():
            self._refresh_machine_cards_if_a_colour_finished()
        self._schedule_auto_refresh()

    def _refresh_machine_cards_if_a_colour_finished(self) -> None:
        """Time moves on between uploads: when a colour's dyeing ends it leaves the machine cards and joins the
        "In Q.C" ticket, so the dashboard is redrawn (same render as a data refresh)."""
        if self._finished_signature is None:
            return
        copertura = getattr(self.situazione_tab, "loaded_frames", {}).get("copertura")
        try:
            signature = frozenset(business_logic.completed_bagno_keys(copertura))
        except Exception:  # noqa: BLE001 -- a bad Copertura row must not stop the page refreshing
            logger.warning("Overview: could not look for finished colours", exc_info=True)
            return
        if signature != self._finished_signature:
            self.refresh(force=True)

    def _current_data_signature(self):
        """Return cheap revision counters maintained by the source tabs."""
        prezzi_df = getattr(self.prezzi_tab, "_base_df", None)
        prezzi_issues = getattr(self.prezzi_tab, "_validation_issues", ())
        return (
            getattr(self.situazione_tab, "_data_revision", 0),
            getattr(self.situazione_tab, "_copertura_revision", 0),
            getattr(self.magazino_tab, "_data_revision", 0),
            getattr(self.prezzi_tab, "_loaded_source_path", ""),
            len(prezzi_df) if isinstance(prezzi_df, pd.DataFrame) else 0,
            tuple((issue.get("key"), issue.get("message")) for issue in prezzi_issues),
            len(notifications.list_open()),
        )

    @auth.requires("can_import_data")
    def _on_choose_data_folder(self) -> None:
        """Choose the master data folder (the factory files: Articoli, DFM, WINCOINT ...) and remember it in the preferences."""
        initial = str(self._data_folder) if self._data_folder else None
        path = filedialog.askdirectory(
            title="Select Data Folder containing factory files (Articoli, DFM, WINCOINT, etc.)",
            initialdir=initial,
        )
        if not path:
            return
        self._data_folder = Path(path).expanduser().resolve()
        self._lbl_folder.config(text=str(self._data_folder), foreground="#111827")
        # Persist immediately in the same settings store used at startup.
        # The absolute path also avoids a changed working directory making a
        # valid selected folder look missing on the next launch.
        self._prefs["master_data_dir"] = str(self._data_folder)
        if self._save_prefs:
            self._save_prefs(master_data_dir=str(self._data_folder))
        # Selecting the folder only stores the master directory. The update
        # button is the only action that reads and distributes its files.
        self._lbl_sync_status.config(text="● Folder saved — press Update All Data", foreground="#1565C0")

    @auth.requires("can_import_data")
    def _on_sync_all_data(self) -> None:
        """Import every file found in the master data folder into the other pages.

        Makes sure the lazily-built pages exist, remembers the chosen folder, then runs
        master_import on a worker thread and, when it ends, refreshes Situazione and the
        status line.  Order input files are never auto-selected here.
        """
        from tkinter import messagebox
        # Reload the persisted value on every update click. This covers the
        # case where Overview was rebuilt or another tab replaced its prefs
        # mapping after the folder was selected.
        saved_folder = load_settings().get("master_data_dir")
        if saved_folder:
            candidate = Path(str(saved_folder)).expanduser()
            if candidate.is_dir():
                self._data_folder = candidate.resolve()
                self._lbl_folder.config(text=str(self._data_folder), foreground="#111827")
        saved_produzione_folder = load_settings().get("produzione_folder")
        from parsers.prod_lookup import load_prod_cache
        prod_cache = load_prod_cache()
        if prod_cache.get("source_path") or prod_cache.get("source_folder"):
            saved_produzione_folder = (prod_cache.get("source_folder")
                                       or prod_cache.get("source_path", ""))
        if saved_produzione_folder:
            candidate = Path(str(saved_produzione_folder)).expanduser()
            if candidate.exists():
                self._produzione_folder = candidate.resolve()
                self._lbl_produzione_folder.config(text=str(self._produzione_folder), foreground="#111827")

        missing_paths = []
        if not self._produzione_folder or not self._produzione_folder.exists():
            missing_paths.append("PRODUZIONE file or folder")
        if not self._data_folder or not self._data_folder.is_dir():
            missing_paths.append("master data folder")
        if missing_paths:
            messagebox.showwarning(
                "Folders not selected",
                "Select these folders first, then press Update All Data:\n- " + "\n- ".join(missing_paths),
            )
            return

        # Master-data synchronization needs the Create/Order consumers. They
        # are intentionally lazy at startup, so materialize them only after
        # both required folders have been validated.
        if self._ensure_heavy_tabs:
            try:
                self._ensure_heavy_tabs()
            except Exception as exc:  # noqa: BLE001
                messagebox.showerror("Startup", f"Could not prepare required pages:\n{exc}")
                return

        # Selecting a folder never imports it. This is the single point that
        # starts both the monthly PRODUZIONE merge and the master-data sync.
        try:
            if self._produzione_folder.is_dir():
                self.situazione_tab._queue_produzione_folder(self._produzione_folder)
            else:
                self.situazione_tab._queue_handle_upload("data_prod", str(self._produzione_folder))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Produzione upload", f"Could not start the PRODUZIONE import:\n{exc}", parent=self)
            return

        self._btn_sync.config(state="disabled")
        self._lbl_sync_status.config(text="⏳ Synchronizing all factory files in background...", foreground="#1565C0")

        import threading
        import pipelines.master_import as master_import

        def worker():
            """Worker thread of the sync: run master_import.import_master_directory for the
            folder and pass what was loaded / skipped (or the error) to apply_result.
            """
            try:
                loaded, skipped = master_import.import_master_directory(
                    self._data_folder,
                    self.situazione_tab,
                    self.magazino_tab,
                    self.biglietti_tab,
                    self.prezzi_tab,
                    # Order input files belong to Create (EXCEL+Biglietti)
                    # and must never be auto-selected by Overview.
                    # PRODUZIONE is selected through its dedicated monthly
                    # folder button and is queued above, so master_import must
                    # not choose a random workbook from the other folder.
                    skip_keys={"data_ordine", "dispo_bagno", "data_prod"},
                    settimana_tab=self.settimana_tab,
                )
                err = None
            except Exception as exc:  # noqa: BLE001
                loaded, skipped, err = [], [], str(exc)

            def apply_result():
                """UI-thread end of the sync: show the result (or the error), re-enable the
                button and, when every source Situazione needs came through, refresh it too.
                """
                self._btn_sync.config(state="normal")
                if err:
                    self._lbl_sync_status.config(text=f"✖ Sync error: {err}", foreground="#C62828")
                    messagebox.showerror("Sync Failed", f"Failed to sync data folder:\n{err}")
                    return

                now_str = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
                self._lbl_sync_status.config(text=f"✔ Synced ({len(loaded)} sources) at {now_str}", foreground="#2E7D32")
                self._lbl_updated.config(text=f"Last sync: {now_str}")

                # The individual _handle_upload/_on_upload_magazino calls
                # inside import_master_directory populate each tab's
                # in-memory frames and caches, but Situazione's own table
                # (compute_situation + its Treeview) only recomputes when
                # its own Refresh runs -- do that now too, silently, if
                # every source it needs actually came through this sync.
                try:
                    st = self.situazione_tab
                    required = {"wincoint", "dfm", "data_prod", "copertura", "uscita", "qualita"}
                    if st is not None and required.issubset(getattr(st, "loaded_frames", {}).keys()):
                        st._on_refresh()
                except Exception as _ignored:
                    logger.debug("gui.tabs.overview_tab.apply_result: ignored %r", _ignored)

                # Propagate to every other tab that keeps its own live
                # in-memory copy of a shared source (Kamal/Ordine MED/
                # Magazino Filato/Situazione Settimanale/Ordine Elvy/Prezzi)
                # -- otherwise they'd only pick up what this sync just wrote
                # next time the user happens to interact with them.
                if self._on_shared_cache_changed:
                    try:
                        self._on_shared_cache_changed()
                    except Exception as _ignored:
                        logger.debug("gui.tabs.overview_tab.apply_result: ignored %r", _ignored)
                    # Magazino and the shared DFM/Produzione consumers finish
                    # their own parsing in workers. Re-run the fan-out after
                    # those caches have had time to become available.
                    self.after(1000, self._refresh_shared_tabs)

                self._wait_for_production_then_run_analysis()

                msg_parts = []
                if loaded:
                    msg_parts.append("✅ Successfully Loaded & Distributed:\n" + "\n".join(f"  • {item}" for item in loaded))
                if skipped:
                    msg_parts.append("\n⚠️ Missing / Not Found in Folder:\n" + "\n".join(f"  • {item}" for item in skipped))

                summary = "\n".join(msg_parts) if msg_parts else "No recognized files found in folder."
                messagebox.showinfo("Data Synchronization Complete", summary)
                self.refresh(force=True)

            post_to_ui(self, apply_result)

        threading.Thread(target=worker, daemon=True).start()

    def _wait_for_production_then_run_analysis(self, attempt: int = 0) -> None:
        """Run Data Analysis once the folder upload worker has published production."""
        if not self._on_data_synced or not self.winfo_exists():
            return
        uploading = getattr(self.situazione_tab, "_source_uploading", set())
        loaded = getattr(self.situazione_tab, "loaded_frames", {})
        required = {"wincoint", "dfm", "data_prod", "copertura", "uscita", "qualita"}
        if required.issubset(loaded) and not uploading.intersection(required):
            self.after(100, self._on_data_synced)
            return
        if attempt < 1200:      # up to 10 minutes: a first import of many monthly workbooks is slow
            self.after(500, lambda: self._wait_for_production_then_run_analysis(attempt + 1))

    def _refresh_shared_tabs(self, attempt: int = 0) -> None:
        """Retry shared-source fan-out after background upload handlers finish."""
        if not self.winfo_exists():
            return
        if self._on_shared_cache_changed:
            try:
                self._on_shared_cache_changed()
            except Exception as _ignored:
                logger.debug("gui.tabs.overview_tab._refresh_shared_tabs: ignored %r", _ignored)
        if attempt < 7:
            self.after(1000, lambda: self._refresh_shared_tabs(attempt + 1))

    def refresh(self, force: bool = False) -> None:
        signature = self._current_data_signature()
        if not force and self._data_signature == signature:
            return
        df = getattr(self.situazione_tab, "current_df", None)
        df = df.copy() if isinstance(df, pd.DataFrame) else pd.DataFrame()
        self._render(df)
        self._data_signature = signature
        self._lbl_updated.config(text=f"Ultimo aggiornamento: {pd.Timestamp.now():%Y-%m-%d %H:%M:%S}")

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------
    def _render(self, df: pd.DataFrame) -> None:
        """Rebuild the dashboard from the Situazione data.

        Computes the groups behind each card (shortages marked PG-X, Q.C delays,
        delivery delays, Elvy colours, price errors, price changes ...) and draws the
        cards and the clickable tables.
        """
        for frame in (self._cards_frame, self._tables_frame):
            for widget in frame.winfo_children():
                widget.destroy()
        self._has_rendered = True
        self._table_count = 0

        if not df.empty:
            for col in ("cliente", "colore", "titolo", "comment", "new_comment", "custom"):
                values = df[col] if col in df.columns else pd.Series("", index=df.index)
                df[col] = values.fillna("").astype(str).str.strip()

        copertura = getattr(self.situazione_tab, "loaded_frames", {}).get("copertura")
        ready_df, shortage_df, check_df, dyeing_df = build_overview_partita_tickets(
            df, copertura
        )

        n_shortage_partite = _partita_count(shortage_df)
        n_ready_partite = _partita_count(ready_df)
        n_qc_partite = _partita_count(check_df)
        n_dyeing_partite = _partita_count(dyeing_df)
        elvy_mask = df.get("cliente", pd.Series("", index=df.index)).astype(str).str.upper().isin({"ELVY", "3009", "3009.0"})
        elvy_df = df.loc[elvy_mask].copy()
        elvy_delivery = pd.to_datetime(elvy_df.get("delivery_date", pd.Series(index=elvy_df.index)), errors="coerce")
        elvy_total_colors = elvy_df["colore"].nunique() if not elvy_df.empty and "colore" in elvy_df else 0
        today = pd.Timestamp.now().normalize()
        elvy_due_mask = _delivery_due_within_days(elvy_delivery, DELIVERY_ALERT_DAYS, today)
        elvy_due_colors = int(elvy_due_mask.sum())
        elvy_due_df = elvy_df.loc[elvy_due_mask].copy()
        elvy_due_df["days_to_delivery"] = (
            elvy_delivery.loc[elvy_due_mask].dt.normalize()
            - today
        ).dt.days
        critical_df = build_critical_delivery_colors(df, today=today)
        totale_cols = ["cliente", "articolo", "titolo", "codice", "colore", "partita", "rocche",
                       "mc", "cq", "bagno", "new_comment", "delivery_date"]
        self._add_card(0, "📋 Totale partite", f"{_partita_count(df):,}",
                        on_click=lambda: self._open_data_ticket("Totale partite", df, totale_cols, "totale_partite.xlsx"))
        ready_cols = ["cliente", "codice", "colore", "titolo", "prezzo", "prezzo_lisini", "partita", "rocche", "mc", "bagno"]
        self._add_card(1, "📦 Pronte da spedire", f"{n_ready_partite:,}",
                        on_click=lambda: self._open_data_ticket("Colori pronti da spedire (senza uscita)", ready_df, ready_cols, "colori_pronti.xlsx"))
        shortage_cols = ["cliente", "codice", "colore", "titolo", "ordine", "riga", "partita", "rocche", "comment", "raw_yarn_match"]
        self._add_card(2, "⚠️ In attesa di filato", f"{n_shortage_partite:,}",
                        on_click=lambda: self._open_data_ticket("Colori in attesa di filato", shortage_df, shortage_cols, "colori_filato_mancante.xlsx"))
        check_cols = ["cliente", "codice", "colore", "titolo", "partita", "bagno", "rocche", "days_in_qc", "new_comment"]
        self._add_card(3, "⚠️ In Q.C", f"{n_qc_partite:,}", danger_card=not check_df.empty,
                        on_click=lambda: self._open_data_ticket("In Q.C (tinti, in attesa di controllo qualità / fattura)", check_df, check_cols, "colori_in_qc.xlsx"))
        elvy_cols = ["articolo", "titolo", "codice", "colore", "prezzo", "ordine", "riga", "data",
                     "partita", "rocche", "mc", "comment", "cq", "bagno", "new_comment",
                     "delivery_date", "days_to_delivery"]
        self._add_card(9, "🎨 Elvy: totale colori", f"{elvy_total_colors:,}",
                        on_click=lambda: self._open_data_ticket("Tutti i colori Elvy", elvy_df, elvy_cols, "colori_elvy.xlsx"))
        self._add_card(5, f"📅 Elvy: entro {DELIVERY_ALERT_DAYS} giorni", f"{elvy_due_colors:,}",
                        danger_card=elvy_due_colors > 0,
                        on_click=lambda: self._open_data_ticket(f"Elvy: consegna entro {DELIVERY_ALERT_DAYS} giorni", elvy_due_df, elvy_cols, "elvy_entro_giorni.xlsx"))

        price_change_df = self._price_change_df()
        price_anomalies_df, price_problem_colors = price_error_card(df)
        price_anomalies_cols = ["cliente", "articolo", "codice", "colore", "prezzo", "prezzo_lisini", "ordine", "riga", "partita_colore", "bagno", "mc", "issue"]
        self._add_card(
            6, "💲 Errori Prezzo — colori", str(price_problem_colors),
            danger_card=price_problem_colors > 0,
            on_click=lambda: self._open_data_ticket(
                "Errori Prezzo (Situazione Generale)", price_anomalies_df,
                price_anomalies_cols, "errori_prezzo.xlsx",
            ),
        )
        price_change_cols = ["CLARTICOLO", "CLCOLORE", "CLDESCR", "CATEGORY", "old_price", "new_price", "pct_change", "changed_on", "issue"]
        self._add_card(
            7, "⚠ Price Changes", f"{len(price_change_df):,}",
            danger_card=not price_change_df.empty,
            on_click=lambda: self._open_data_ticket("Price Changes (Listini)", price_change_df, price_change_cols, "price_changes.xlsx"),
        )
        critical_cols = [
            "cliente", "codice", "colore", "ordine", "riga", "rocche", "delivery_date",
            "days_to_delivery", "fase_produzione", "bagno", "mc", "critical_status",
        ]
        self._add_card(
            8, "🔴 Colori critici", f"{len(critical_df):,}",
            danger_card=not critical_df.empty,
            on_click=lambda: self._open_data_ticket(
                "Colori critici vicino/scaduti alla consegna",
                critical_df, critical_cols, "colori_critici_consegna.xlsx",
            ),
        )
        self._add_card(
            4, "🎨 Da Tingere", f"{n_dyeing_partite:,}",
            danger_card=bool(
                not dyeing_df.empty
                and dyeing_df["new_comment"].astype(str).str.casefold().eq("check").any()
            ),
            on_click=lambda: self._open_data_ticket(
                "Da Tingere", dyeing_df, DYEING_TICKET_COLUMNS,
                "da_tingere.xlsx", highlight_check_rows=True,
            ),
        )

        self._add_machine_summary(df)

    def _add_machine_summary(self, situation_df: pd.DataFrame) -> None:
        """Render clickable Copertura machine totals as schedule cards."""
        copertura = getattr(self.situazione_tab, "loaded_frames", {}).get("copertura")
        schedule = business_logic.build_active_machine_schedule(situation_df, copertura)
        self._finished_signature = frozenset(business_logic.completed_bagno_keys(copertura))
        self._machine_schedule = schedule
        self._machine_schedule_signature = (
            getattr(self.situazione_tab, "_data_revision", 0),
            getattr(self.situazione_tab, "_copertura_revision", 0),
        )
        counts = {machine: 0 for machine in range(3, 13)}
        if not schedule.empty:
            counts.update(schedule["machine"].value_counts().to_dict())
        machines = sorted(counts)

        frame = tk.LabelFrame(
            self._cards_frame, text="Copertura macchine", bg="#f8fafc", fg="#16324f",
            font=("Segoe UI", 10, "bold"), padx=8, pady=6,
        )
        frame.grid(
            row=2, column=0, columnspan=self.CARD_GRID_COLUMNS,
            padx=2, pady=(0, 10), sticky="ew",
        )
        for column in range(self.CARD_GRID_COLUMNS):
            self._cards_frame.columnconfigure(column, weight=1, uniform="overview_card")

        covered_until = business_logic.machine_coverage_until

        for index, machine in enumerate(machines):
            count = int(counts[machine])
            empty = count == 0
            card = tk.Frame(
                frame, bg="#fee2e2" if empty else "#eaf2f8",
                highlightbackground="#ef4444" if empty else "#cbd5e1",
                highlightthickness=1, width=110, height=68,
            )
            card.grid(row=0, column=index, padx=3, pady=3, sticky="ew")
            card.grid_propagate(False)
            frame.columnconfigure(index, weight=1, minsize=106)
            click = lambda _event, selected_machine=machine: self._open_machine_schedule(selected_machine, schedule)
            card.bind("<Button-1>", click)
            tk.Label(card, text=business_logic.machine_label(machine),
                     bg=card["bg"], fg="#991b1b" if empty else "#16324f",
                     font=("Segoe UI", 9, "bold"), anchor="center").pack(fill="x")
            for child in card.winfo_children():
                child.bind("<Button-1>", click)
            tk.Label(card, text=f"{count} colori", bg=card["bg"], fg="#991b1b" if empty else "#344054",
                     font=("Segoe UI", 12, "bold"), anchor="center").pack(fill="x")
            tk.Label(card, text=f"Fino al: {covered_until(count)}", bg=card["bg"],
                     fg="#991b1b" if empty else "#667085",
                     font=("Segoe UI", 9, "bold"), anchor="center").pack(fill="x", pady=(3, 0))

            for child in card.winfo_children():
                child.bind("<Button-1>", click)

    def machine_totals_for_med(self) -> dict[int, int]:
        """Return the queue counts from the same machine schedule shown on Overview."""
        signature = (
            getattr(self.situazione_tab, "_data_revision", 0),
            getattr(self.situazione_tab, "_copertura_revision", 0),
        )
        if signature != self._machine_schedule_signature or self._machine_schedule is None:
            situation = getattr(self.situazione_tab, "current_df", None)
            copertura = getattr(self.situazione_tab, "loaded_frames", {}).get("copertura")
            self._machine_schedule = business_logic.build_active_machine_schedule(situation, copertura)
            self._machine_schedule_signature = signature
        schedule = self._machine_schedule
        if schedule.empty:
            return {}
        return {int(machine): int(count) for machine, count in schedule["machine"].value_counts().items()}

    def _open_machine_schedule(self, machine: int, schedule: pd.DataFrame) -> None:
        """Show the Copertura-ordered dyeing sequence for one machine."""
        window = tk.Toplevel(self)
        bind_escape_to_close(window)
        keep_window_on_top(window)
        machine_name = business_logic.machine_label(machine)
        window.title(f"Copertura macchine — {machine_name}")
        window.geometry("1100x520")
        window.minsize(780, 380)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(
            window,
            text=f"Dyeing schedule for {machine_name} — 2 colors/day; Friday off; 3 days for quality/invoice",
            font=("Segoe UI", 12, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=10, pady=8)
        toolbar = ttk.Frame(window)
        toolbar.grid(row=0, column=0, sticky="e", padx=10, pady=8)
        search = tk.StringVar(master=window)
        window._search_var = search
        ttk.Label(toolbar, text="Search:").pack(side="left")
        entry = ttk.Entry(toolbar, textvariable=search, width=28)
        entry.pack(side="left", padx=5)
        ttk.Button(toolbar, text="Clear", command=lambda: search.set("")).pack(side="left", padx=(5, 0))
        columns = [
            "cliente", "articolo", "titolo", "codice", "colore", "ordine", "riga",
            "partita", "rocche", "dye_date", "delivery_target",
            "delivery_difference", "bagno",
        ]
        machine_df = schedule[schedule["machine"] == machine][columns].copy() if not schedule.empty else schedule.reindex(columns=columns)
        if not machine_df.empty:
            clients = machine_df["cliente"].map(business_logic._is_elvy_client)
            if clients.all():
                delivery_label = "Delivery Date"
            elif clients.any():
                delivery_label = "Consegna / Delivery Date"
            else:
                delivery_label = "Consegna"

        # Delivery target is Delivery Date for ELVY (3009), Consegna otherwise.
        labels = {
            "dye_date": "Data tintura",
            "delivery_target": delivery_label if not machine_df.empty else "Consegna",
            "delivery_difference": "Differenza (gg)",
            "bagno": "Bagno",
            "colore": "Colore",
            "codice": "Codice",
            "titolo": "Titolo",
            "articolo": "Articolo",
            "partita": "Partita",
            "rocche": "Rocche",
            "cliente": "Cliente",
            "ordine": "Ordine",
            "riga": "Riga",
        }
        tree = ttk.Treeview(window, columns=columns, show="headings")
        tree.tag_configure("stripe_a", background="#ffffff", foreground="#25364d")
        tree.tag_configure("stripe_b", background="#eef4fb", foreground="#25364d")
        sort_state: dict[str, bool] = {}
        model = TableModel(columns)

        def prepare() -> None:
            """Format the two date columns for the whole table in one pass and cache the rows."""
            model.load(_format_display_dates(machine_df, ["dye_date", "delivery_target"]))

        def sort_col(col):
            nonlocal machine_df
            if machine_df.empty:
                return
            ascending = sort_state.get(col, True)
            sort_key = (
                (lambda values: pd.to_numeric(values, errors="coerce"))
                if col == "delivery_difference"
                else (lambda values: values.astype(str))
            )
            machine_df = machine_df.sort_values(by=col, ascending=ascending, key=sort_key)
            sort_state[col] = not ascending
            prepare()
            render()

        for col in columns:
            tree.heading(col, text=labels[col], anchor="center", command=lambda c=col: sort_col(c))
        tree.grid(row=1, column=0, sticky="nsew", padx=10)
        scroll = ttk.Scrollbar(window, orient="vertical", command=tree.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(window, orient="horizontal", command=tree.xview)
        xscroll.grid(row=2, column=0, sticky="ew", padx=10)
        tree.configure(yscrollcommand=scroll.set, xscrollcommand=xscroll.set)

        def render(*_args):
            rows = model.visible(search.get())
            tree.delete(*tree.get_children())
            for index, values in enumerate(rows):
                tree.insert("", "end", values=values, tags=("stripe_a" if index % 2 == 0 else "stripe_b",))

        prepare()
        fit_columns(tree, columns, model.rows)               # widths follow the data
        render()
        search.trace_add("write", debounced(window, render))

        tick_id: list = [None]

        def drop_finished_colours() -> None:
            """A colour whose dyeing has ended leaves the table (a machine with none left shows an empty one)."""
            nonlocal machine_df
            if machine_df.empty:
                return
            copertura = getattr(getattr(self, "situazione_tab", None), "loaded_frames", {}).get("copertura")
            finished = business_logic.completed_bagno_keys(copertura)
            if not finished:
                return
            keep = [business_logic.bagno_key(bagno) not in finished for bagno in machine_df["bagno"]]
            if not all(keep):
                machine_df = machine_df[keep].reset_index(drop=True)
                prepare()
                render()

        def tick() -> None:
            tick_id[0] = None
            try:
                if not window.winfo_exists():
                    return
                drop_finished_colours()
                tick_id[0] = window.after(MACHINE_WINDOW_TICK_MS, tick)
            except tk.TclError:
                return                                       # the window closed while we were working
            except Exception:  # noqa: BLE001 -- a bad Copertura row must not break the open table
                logger.warning("Machine table: could not look for finished colours", exc_info=True)
                tick_id[0] = window.after(MACHINE_WINDOW_TICK_MS, tick)

        def stop_ticking(event) -> None:
            if event.widget is window and tick_id[0] is not None:
                try:
                    window.after_cancel(tick_id[0])
                except tk.TclError:
                    pass
                tick_id[0] = None

        window.bind("<Destroy>", stop_ticking, add="+")
        tick_id[0] = window.after(MACHINE_WINDOW_TICK_MS, tick)

        def export_visible() -> None:
            term = search.get().strip().casefold()
            visible_df = machine_df
            if term:
                mask = machine_df.astype(str).apply(
                    lambda column: column.str.casefold().str.contains(term, regex=False)
                ).any(axis=1)
                visible_df = machine_df.loc[mask]
            # The dates are written the way the table shows them (DD/MM/YYYY), not as raw timestamps.
            export_dataframe_fast(
                _format_display_dates(visible_df, ["dye_date", "delivery_target"]).rename(columns=labels),
                f"machine_{machine}_dyeing_schedule.xlsx", window, sheet_title=f"M{machine}",
            )

        buttons = ttk.Frame(window, padding=10)
        buttons.grid(row=3, column=0, columnspan=2, sticky="ew")
        ttk.Button(
            buttons, text="Export Excel", command=export_visible,
        ).pack(side="left")
        ttk.Button(buttons, text="Close", command=window.destroy).pack(side="right")
        _focus_entry_when_ready(window, entry)

    def _price_change_df(self) -> pd.DataFrame:
        """Listini price transitions over the alert threshold (see detect_price_anomalies)."""
        prezzi_tab = self.prezzi_tab
        base_df = getattr(prezzi_tab, "_base_df", None)
        if not isinstance(base_df, pd.DataFrame) or base_df.empty:
            return pd.DataFrame(columns=[
                "CLARTICOLO", "CLCOLORE", "CLDESCR", "CATEGORY", "old_price",
                "new_price", "pct_change", "changed_on", "issue",
            ])
        from calculate.prezzi import detect_price_anomalies
        return detect_price_anomalies(base_df, min_pct_change=10.0)

    def _add_card(self, col: int, title: str, value: str, alert: bool = False, danger: bool = False,
                  red_border: bool = False, on_click=None, danger_card: bool = False) -> None:
        """Add one dashboard card (title, value, alert/danger styling) at its grid position, five per row; clicking it runs on_click."""
        card_style = (
            "Overview.CriticalCard.TFrame" if danger_card
            else "Overview.DangerBorderCard.TFrame" if red_border
            else "Overview.AlertCard.TFrame" if alert else "Overview.Card.TFrame"
        )
        title_style = (
            "Overview.CriticalCardTitle.TLabel" if danger_card
            else "Overview.AlertCardTitle.TLabel" if alert else "Overview.CardTitle.TLabel"
        )
        value_style = (
            "Overview.CriticalCardValue.TLabel" if danger_card
            else "Overview.DangerCardValue.TLabel" if danger
            else "Overview.AlertCardValue.TLabel" if alert else "Overview.CardValue.TLabel"
        )
        card = ttk.Frame(self._cards_frame, style=card_style, padding=(14, 12))
        grid_row = col // 5
        item_in_row = col % 5
        # Keep five equal-width cards on every row, including the row that
        # contains Price Changes.
        span = 4
        grid_column = item_in_row * span
        card.grid(
            row=grid_row, column=grid_column, columnspan=span,
            padx=3, pady=4, sticky="nsew",
        )
        self._cards_frame.rowconfigure(grid_row, weight=1, minsize=82)
        card.configure(padding=(10, 8))
        title_label = ttk.Label(card, text=title, style=title_style, wraplength=150)
        title_label.pack(anchor="w")
        value_label = ttk.Label(card, text=value, style=value_style)
        value_label.pack(anchor="w", pady=(4, 0))
        if on_click is not None:
            for widget in (card, title_label, value_label):
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>", lambda _event, cb=on_click: cb())

    def _open_data_ticket(self, title: str, df: pd.DataFrame, cols: list[str], export_filename: str,
                          column_headers: dict[str, str] | None = None,
                          highlight_check_rows: bool = False) -> None:
        """Generic ticket popup for an Overview card: search/clear toolbar,
        a Treeview in the same column order given, and an Export Excel that
        classifies each column's format from its own data -- the same
        pattern used for the Copertura macchine per-machine ticket."""
        window = tk.Toplevel(self)
        bind_escape_to_close(window)
        keep_window_on_top(window)
        window.title(title)
        window.geometry("1100x520")
        window.minsize(780, 380)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(window, text=title, font=("Segoe UI", 12, "bold")).grid(row=0, column=0, sticky="w", padx=10, pady=8)
        toolbar = ttk.Frame(window)
        toolbar.grid(row=0, column=0, sticky="e", padx=10, pady=8)
        search = tk.StringVar(master=window)
        window._search_var = search
        ttk.Label(toolbar, text="Search:").pack(side="left")
        search_entry = ttk.Entry(toolbar, textvariable=search, width=28)
        search_entry.pack(side="left", padx=5)
        ttk.Button(toolbar, text="Clear", command=lambda: search.set("")).pack(side="left", padx=(5, 0))

        display_df = _format_display_dates(df, ["data", "consegna", "delivery_date", "tinto", "data_qualita", "data_uscita"])
        available_cols = [c for c in cols if display_df.empty or c in display_df.columns] or cols
        headers = column_headers or HEADERS_IT
        tree = ttk.Treeview(window, columns=available_cols, show="headings")
        tree.tag_configure("stripe_a", background="#ffffff", foreground="#25364d")
        tree.tag_configure("stripe_b", background="#eef4fb", foreground="#25364d")
        tree.tag_configure("check", background="#fee2e2", foreground="#991b1b")
        sort_state: dict[str, bool] = {}
        model = TableModel(available_cols)

        def sort_col(col):
            nonlocal subset_df
            if subset_df.empty:
                return
            ascending = sort_state.get(col, True)
            sort_key = (
                (lambda values: pd.to_numeric(values, errors="coerce"))
                if col == "days_to_delivery"
                else (lambda values: values.astype(str))
            )
            subset_df = subset_df.sort_values(by=col, ascending=ascending, key=sort_key)
            sort_state[col] = not ascending
            model.load(subset_df)
            render()

        for col in available_cols:
            tree.heading(col, text=headers.get(col, col.capitalize()), anchor="center", command=lambda c=col: sort_col(c))
        tree.grid(row=1, column=0, sticky="nsew", padx=10)
        scroll = ttk.Scrollbar(window, orient="vertical", command=tree.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(window, orient="horizontal", command=tree.xview)
        xscroll.grid(row=2, column=0, sticky="ew", padx=10)
        tree.configure(yscrollcommand=scroll.set, xscrollcommand=xscroll.set)
        subset_df = display_df[available_cols] if not display_df.empty else display_df.reindex(columns=available_cols)

        def render(*_args):
            rows = model.visible(search.get())
            tree.delete(*tree.get_children())
            check_index = available_cols.index("new_comment") if (
                highlight_check_rows and "new_comment" in available_cols
            ) else None
            for index, values in enumerate(rows):
                is_check = (
                    check_index is not None
                    and str(values[check_index]).strip().casefold() == "check"
                )
                tag = "check" if is_check else "stripe_a" if index % 2 == 0 else "stripe_b"
                tree.insert("", "end", values=values, tags=(tag,))

        model.load(subset_df)
        fit_columns(tree, available_cols, model.rows)        # widths follow the data, not a fixed 115/170
        render()
        search.trace_add("write", debounced(window, render))

        def export_visible() -> None:
            term = search.get().strip().casefold()
            visible_df = subset_df
            if term:
                mask = subset_df.astype(str).apply(
                    lambda column: column.str.casefold().str.contains(term, regex=False)
                ).any(axis=1)
                visible_df = subset_df.loc[mask]
            export_dataframe_typed(
                visible_df.rename(columns=lambda c: headers.get(c, c.capitalize())),
                export_filename, window, sheet_title=title[:31] or "Export",
            )

        buttons = ttk.Frame(window, padding=10)
        buttons.grid(row=3, column=0, columnspan=2, sticky="ew")
        ttk.Button(
            buttons, text="Export Excel", command=export_visible,
        ).pack(side="left")
        ttk.Button(buttons, text="Close", command=window.destroy).pack(side="right")
        _focus_entry_when_ready(window, search_entry)
