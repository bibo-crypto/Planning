"""Data Biglietti -> OrderRecord: the ONE input file of the Biglietti page.

Data Biglietti is the Dispo export: one row per colour line, with the Partita (colour batch), the Dispo number, the bagno
(Ragg), the machine code, the cones (Qta Disposta), the requested date and the ``Note`` column, which is the order comment
(raw batch, MED fields ...).  The customer of a row is not in the file: it is found from the start of its Articolo in
Master Data > Articolo -> Cliente (``utility.master_data.customer_for_articolo``).

The columns are found by their header (the export's header rows are the first rows, before the first data row); a header
that is missing or repeated stops the conversion with a message naming it, and the bagno column is the one whose values look
like a bagno (T1968) on every row, because the export also has a 'Bagno' column holding something else.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import openpyxl

from calculate.raw_batch import LOT_CUSTOMER_CODES
from exporters.biglietti.fields import (
    _clean,
    _first_match,
    _key,
    _number,
    _order_number,
    _raw_batch_from_comment,
)
from exporters.biglietti.loaders import (
    _DEFAULT_KAMAL_NAME,
    _ERP_DUMP_CUSTOMER_CODES,
    KAMAL_CODE,
    _machine_number_from_dispo_code,
    _master_data_customer_name,
)
from exporters.biglietti.records import OrderRecord
from utility.utils import logger

_BAGNO_RE = re.compile(r"^[A-Za-z]\d{3,}$")          # T1732
_DATA_CELL_RE = re.compile(r"^\d{4,}$")


class BigliettiInputError(ValueError):
    """Data Biglietti cannot be used: the message says what to fix."""


# --------------------------------------------------------------------------- reading the files
def _read_data_biglietti(path: Path) -> tuple[list[str], list[list[Any]]]:
    """(header hints, data rows).  The header rows are those before the first row holding data."""
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        sheet = wb["Sheet1"] if "Sheet1" in wb.sheetnames else wb.worksheets[0]
        rows = [list(r) for r in sheet.iter_rows(values_only=True)]
    finally:
        wb.close()

    def is_data(row: list[Any]) -> bool:
        return any(
            (isinstance(v, (int, float, datetime, date)) and not isinstance(v, bool))
            or (isinstance(v, str) and _DATA_CELL_RE.match(v.strip()))
            for v in row
        )

    first = next((i for i, row in enumerate(rows) if is_data(row)), None)
    if first is None:
        raise BigliettiInputError("Data Biglietti has no data rows.")
    width = max((len(r) for r in rows), default=0)
    hints = [""] * width
    for header_row in rows[:first]:
        for i, value in enumerate(header_row):
            if not hints[i]:
                hints[i] = _key(value)
    data = [r + [None] * (width - len(r)) for r in rows[first:] if any(_clean(v) for v in r)]
    return hints, data


# --------------------------------------------------------------------------- the columns and the records
def _header_column(hints: list[str], *names: str, required: bool = True, first: bool = False) -> int | None:
    """The column whose header is exactly one of *names* (compared as ``_key``); a missing or repeated one stops the conversion."""
    wanted = {_key(n) for n in names}
    found = [i for i, hint in enumerate(hints) if hint in wanted]
    if len(found) == 1 or (found and first):          # first=True: the export repeats some names, the first one is the wanted one
        return found[0]
    if not found:
        if required:
            raise BigliettiInputError(f"Data Biglietti has no '{names[0]}' column: this does not look like the Data Biglietti export.")
        return None
    raise BigliettiInputError(f"Data Biglietti has the column '{names[0]}' more than once, so it cannot be told which one is right.")


def locate_data_columns(hints: list[str], data: list[list[Any]]) -> dict[str, int]:
    """Column index of every field the tickets need, read from the header of Data Biglietti.

    The header of the ERP export is not trusted blindly: the bagno column is the one (Ragg / Bagno) whose values look like a
    bagno (T1968) on every row, and the colour name is the column right after the colour code, as it always was."""
    found = {
        "partita": _header_column(hints, "Partita"), "articolo": _header_column(hints, "Articolo"),
        "colore": _header_column(hints, "Colore"), "ordine": _header_column(hints, "Ordine"),
        "dispo": _header_column(hints, "Disposizione"), "progressivo": _header_column(hints, "Progressivo"),
        "macchina": _header_column(hints, "Macchina"), "rocche": _header_column(hints, "Qta Disposta"),
        "consegna": _header_column(hints, "Data Richiesta"), "note": _header_column(hints, "Note"),
    }
    if found["colore"] + 1 >= len(hints):
        raise BigliettiInputError("Data Biglietti: the colour name must be in the column right after the colour code.")
    found["colore_nome"] = found["colore"] + 1
    bagno = [i for i, hint in enumerate(hints) if hint in (_key("Ragg"), _key("Bagno"))
             and all(_BAGNO_RE.match(_clean(row[i])) for row in data if any(_clean(v) for v in row))]
    if len(bagno) != 1:
        raise BigliettiInputError("Data Biglietti: no single column (Ragg / Bagno) holds the bagno of every row (a code like T1968).")
    found["bagno"] = bagno[0]
    found["titolo"] = _header_column(hints, "Descrizione Articolo", required=False, first=True)
    return found


def load_biglietti_data(data_path: Path) -> tuple[list[OrderRecord], list[dict[str, Any]]]:
    """One OrderRecord per colour line of Data Biglietti, from that file alone.

    The comment is the ``Note`` column; the customer comes from the Articolo (Master Data > Articolo -> Cliente); every
    other value is the one Data Biglietti always gave.  A row whose Articolo is in no Articolo -> Cliente row, or belongs to a
    customer that has no tickets (the ERP code is not 3004 / 3009 / 3019), is left out -- the unknown Articoli are written to
    the Log.  The cones of every customer are the row's 'Qta Disposta'; the KG of every customer (MED, ELVY, EL KAMAL) is
    worked out later by ``enrich_records`` from the Densita file, by the raw batch of the row.  Returns (records, []).
    """
    from utility import master_data

    hints, data = _read_data_biglietti(Path(data_path))
    cols = locate_data_columns(hints, data)
    result: list[OrderRecord] = []
    unknown: dict[str, int] = {}
    for row in data:
        if not _clean(row[cols["partita"]]):
            continue
        article = _clean(row[cols["articolo"]])
        customer = master_data.customer_for_articolo(article)
        if customer is None:
            unknown[article[:4].upper() or "?"] = unknown.get(article[:4].upper() or "?", 0) + 1
            continue
        code = customer["codice_cliente"]
        if code not in _ERP_DUMP_CUSTOMER_CODES:
            continue
        note = _clean(row[cols["note"]])
        if code in LOT_CUSTOMER_CODES:
            raw_batch = _raw_batch_from_comment(note, code)
        else:
            raw_batch = _first_match(note, r"PG[- ]*([0-9]+)")
        color_code = _clean(row[cols["colore"]])
        common = dict(
            customer_code=code,
            article=article,
            description=note or article,
            additional_raw=note,
            color_code=color_code,
            color_name=_clean(row[cols["colore_nome"]]) or color_code,
            order_no=_order_number(row[cols["ordine"]]),
            order_row=_clean(row[cols["progressivo"]]),
            colored_batch=_clean(row[cols["partita"]]),
            raw_batch=raw_batch,
            quantity_cones=_number(row[cols["rocche"]]),
            dispo=f"D-{int(_number(row[cols['dispo']])):08d}-{int(_number(row[cols['progressivo']])):03d}",
            bagno=_clean(row[cols["bagno"]]),
            delivery=row[cols["consegna"]],
            title=_clean(row[cols["titolo"]]) if cols["titolo"] is not None else "",
            machine=_machine_number_from_dispo_code(row[cols["macchina"]]),
        )
        if code == KAMAL_CODE:
            # No weight here: like MED, the KG of a ticket is worked out in enrich_records from the Densita file (the net
            # weight of the raw batch times the cones of the row).
            result.append(OrderRecord(
                customer_name=_master_data_customer_name(KAMAL_CODE, _DEFAULT_KAMAL_NAME),
                raw_weight=None, formato="7777", commento=note, kg=None, **common,
            ))
            continue
        result.append(OrderRecord(customer_name=customer["cliente"] or ("MED" if code == "3004" else "ELVY"),
                                  raw_weight=None, **common))
    if unknown:
        logger.warning("Data Biglietti: rows left out because their Articolo is not in Master Data > Articolo -> Cliente: %s",
                       ", ".join(f"{start}* ({count})" for start, count in sorted(unknown.items())))
    if not result:
        raise BigliettiInputError(
            "No row of Data Biglietti belongs to customer 3004, 3009 or 3019: check Master Data > Articolo -> Cliente."
            + (f" Articoli without a customer: {', '.join(sorted(unknown))}." if unknown else ""))
    return result, []
