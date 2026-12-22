"""Where each field of a Biglietti ticket is printed in the Word template -- one layout per customer.

The Word template (the Biglietti the planner uploads) is FIXED: its table, its printed labels and its look never change.
What a layout decides is which field is written into which PRINT PLACE of that table, and the planner can clear a place,
put another field in it or move a field to another place.  The same layout is used for every ticket of an order.

* A place is ``(row, cell)`` of the template's first table, 1-based, exactly the numbering word_writer has always used.
* The default layout is today's ticket (``excel_writer.TICKET_CELL_COLUMNS`` and ``TICKET_HEADER_COLUMNS``); only what the
  planner changed is stored, in ``settings/ticket_layout.json``::

      {"EL_KAMAL": {"cells": {"2,4": "", "3,3": "Articolo"}, "header": ["Cliente", "Consegna"]}}

  (``""`` = that place prints nothing.)  A field the program adds later therefore never disappears from a ticket.
* A field is named like its Excel column (Titolo, Partita GG, Rocche, KG, VMM22 ...).  A field whose column the planner
  removed from the customer's Excel sheet, or keeps empty, is never printed (the ``hidden`` set of ``render_ticket``).
* No Tk in here: the layout window (gui/biglietto_settings.py) edits it, word_writer prints it.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Collection, Mapping

from exporters.biglietti.excel_writer import (
    CUSTOMER_BY_CODE, TICKET_CELL_COLUMNS, TICKET_HEADER_COLUMNS, customer_headers,
)
from exporters.biglietti.fields import _clean, _polmoni_segment
from exporters.biglietti.records import OrderRecord
from utility.atomic import atomic_write_text
from utility.utils import APP_DATA_DIR, logger

TICKET_LAYOUT_FILE: Path = APP_DATA_DIR / "settings" / "ticket_layout.json"
HEADER_PLACE = (1, 2)                     # the top line of the ticket
HEADER_SEPARATOR = {"ELVY": "-", "MED": "-", "EL_KAMAL": " - "}
_lock = threading.RLock()


# ---------------------------------------------------------------------------------------------- the fields
def _format_date(value: Any) -> str:
    try:
        return value.strftime("%d/%m/%Y")
    except AttributeError:
        return _clean(value)


def _vmm22_text(r: OrderRecord) -> str:
    vmm = r.vmm22 if r.vmm22 is not None else r.raw_weight
    return f"VMM22( {float(vmm):.2f} )Kg" if vmm is not None else "VMM22(       )Kg"


def _customer_text(r: OrderRecord) -> str:
    return r.customer_name[:3] if r.customer_code == "3004" else r.customer_name      # MED prints its first 3 letters


# label (the Excel column name) -> what the ticket prints for it
FIELD_VALUES = {
    "Dispo/Riga": lambda r: r.dispo, "Articolo": lambda r: r.article, "Titolo": lambda r: r.title,
    "Formato": lambda r: r.formato, "Ordine": lambda r: f"Ordine.  {r.order_no}", "Codice": lambda r: r.color_code,
    "Colore": lambda r: r.color_name, "Rocche": lambda r: r.quantity_cones, "KG": lambda r: r.kg,
    "M/C": lambda r: r.machine, "Partita Col": lambda r: r.colored_batch, "Consegna": lambda r: _format_date(r.delivery),
    "Commento": lambda r: r.commento, "Bagno": lambda r: r.bagno, "Cliente": _customer_text,
    "Partita GG": lambda r: r.raw_batch, "Delivery Date": lambda r: _format_date(r.delivery_date),
    "Partita MED": lambda r: r.partita_med, "Cliente MED": lambda r: r.cliente_med,
    "POLMON": lambda r: _polmoni_segment(r.additional_raw), "Color Tube": lambda r: r.color_tube,
    "VMM22": _vmm22_text, "Prezzo": lambda r: r.prezzo, "Densita` (360-390)": lambda r: r.densita,
}


def printable_fields(customer: str) -> list[str]:
    """The fields a ticket of *customer* can print: the columns of that customer's Excel sheet, in the sheet's order."""
    return [label for label in customer_headers(customer) if label in FIELD_VALUES]


def field_text(label: str, record: OrderRecord) -> Any:
    getter = FIELD_VALUES.get(label)
    return getter(record) if getter else ""


# ---------------------------------------------------------------------------------------------- the layout
@dataclass(frozen=True)
class TicketLayout:
    cells: Mapping[tuple[int, int], str]      # print place -> field ("" = prints nothing)
    header: tuple[str, ...]                   # the fields of the top line, in order
    separator: str = "-"

    def printed_fields(self) -> frozenset[str]:
        return frozenset(label for label in self.cells.values() if label) | frozenset(self.header)


def default_layout(customer: str) -> TicketLayout:
    return TicketLayout(dict(TICKET_CELL_COLUMNS), tuple(TICKET_HEADER_COLUMNS.get(customer, ("Cliente", "Commento"))),
                        HEADER_SEPARATOR.get(customer, "-"))


def _read_all() -> dict[str, dict[str, Any]]:
    try:
        if not TICKET_LAYOUT_FILE.is_file():
            return {}
        data = json.loads(TICKET_LAYOUT_FILE.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 -- a damaged settings file must never stop a print
        logger.warning("Could not read the ticket layout: %s", exc)
        return {}
    return data if isinstance(data, dict) else {}


def _place(key: str) -> tuple[int, int] | None:
    try:
        row, cell = (int(part) for part in str(key).split(","))
    except ValueError:
        return None
    return (row, cell) if row >= 1 and cell >= 1 else None


def load_layout(customer: str) -> TicketLayout:
    """The layout of one customer (ELVY, MED or EL_KAMAL): the default with the planner's changes applied."""
    layout = default_layout(customer)
    with _lock:
        saved = _read_all().get(customer)
    if not isinstance(saved, dict):
        return layout
    cells = dict(layout.cells)
    for key, label in (saved.get("cells") or {}).items():
        place = _place(key)
        if place is not None and isinstance(label, str):
            cells[place] = label
    header = saved.get("header")
    if isinstance(header, list) and all(isinstance(h, str) for h in header):
        return TicketLayout(cells, tuple(header), layout.separator)
    return TicketLayout(cells, layout.header, layout.separator)


def save_layout(customer: str, layout: TicketLayout) -> None:
    """Store only what differs from the default layout (nothing different = no entry)."""
    base = default_layout(customer)
    changes = {f"{r},{c}": layout.cells.get((r, c), "") for (r, c) in set(base.cells) | set(layout.cells)
               if layout.cells.get((r, c), "") != base.cells.get((r, c), "")}
    entry: dict[str, Any] = {}
    if changes:
        entry["cells"] = dict(sorted(changes.items()))
    if tuple(layout.header) != base.header:
        entry["header"] = list(layout.header)
    with _lock:
        data = _read_all()
        if entry:
            data[customer] = entry
        else:
            data.pop(customer, None)
        try:
            atomic_write_text(TICKET_LAYOUT_FILE, json.dumps(data, indent=2, ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001 -- the layout just is not remembered
            logger.warning("Could not save the ticket layout: %s", exc)


def reset_layout(customer: str) -> None:
    save_layout(customer, default_layout(customer))


def ticket_columns(customer: str) -> list[str]:
    """The labels (column names) a customer's Word ticket prints, in the picker's order: the fields of its layout."""
    printed = load_layout(customer).printed_fields()
    return [label for label in customer_headers(customer) if label in printed]


def layout_for_code(customer_code: str) -> TicketLayout:
    return load_layout(CUSTOMER_BY_CODE.get(customer_code, "ELVY"))


# ---------------------------------------------------------------------------------------------- printing
def header_text(r: OrderRecord, layout: TicketLayout, hidden: Collection[str] = ()) -> str:
    """The top line: the layout's header fields, a field that is switched off or blank left out, joined by the separator."""
    parts = [_clean(field_text(label, r)) for label in layout.header if label not in hidden]
    return layout.separator.join(part for part in parts if part)


def cell_texts(r: OrderRecord, layout: TicketLayout, hidden: Collection[str] = ()) -> dict[tuple[int, int], Any]:
    """{print place: text} of one ticket: the header, then every place of the layout (cleared or switched-off = empty)."""
    texts: dict[tuple[int, int], Any] = {HEADER_PLACE: header_text(r, layout, hidden)}
    for place, label in layout.cells.items():
        if place == HEADER_PLACE:
            continue
        texts[place] = "" if (not label or label in hidden) else field_text(label, r)
    return texts


# ---------------------------------------------------------------------------------------------- the template's grid
@dataclass(frozen=True)
class GridCell:
    row: int
    cell: int
    text: str
    free: bool            # nothing printed in the template here: a place where a field may be put
    span: int = 1         # how many grid columns the cell covers (a merged cell)


def read_template_grid(template_path: Path) -> list[list[GridCell]]:
    """The first table of the Word template as rows of cells (1-based row / cell numbers, as the printing uses them)."""
    from docx import Document
    from docx.oxml.ns import qn

    document = Document(str(template_path))
    if not document.tables:
        raise ValueError("The Biglietti template does not contain the ticket table.")
    grid: list[list[GridCell]] = []
    for row_number, tr in enumerate(document.tables[0]._tbl.findall(qn("w:tr")), start=1):
        cells = []
        for cell_number, tc in enumerate(tr.findall(qn("w:tc")), start=1):
            text = "".join(t.text or "" for t in tc.iter(qn("w:t"))).strip()
            tc_pr = tc.find(qn("w:tcPr"))
            v_merge = tc_pr.find(qn("w:vMerge")) if tc_pr is not None else None
            continued = v_merge is not None and v_merge.get(qn("w:val")) in (None, "continue")
            grid_span = tc_pr.find(qn("w:gridSpan")) if tc_pr is not None else None
            try:
                span = max(1, int(grid_span.get(qn("w:val")))) if grid_span is not None else 1
            except (TypeError, ValueError):
                span = 1
            cells.append(GridCell(row_number, cell_number, text, free=(not text and not continued), span=span))
        grid.append(cells)
    return grid


def available_places(grid: list[list[GridCell]], layout: TicketLayout) -> set[tuple[int, int]]:
    """The places the planner may put a field in: the places of the layout and the cells that print nothing in the template."""
    return {(c.row, c.cell) for row in grid for c in row if c.free} | set(layout.cells)
