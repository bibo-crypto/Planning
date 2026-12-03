"""Data Biglietti + WINCOINT -> OrderRecord (the two input files of the Biglietti page).

Data Biglietti is the Dispo export: one row per colour line, with the Partita (colour batch), the
Dispo number, the bagno (Ragg), the machine code, the cones (Qta Disposta) and the requested date.
WINCOINT is the ERP order dump: it gives the customer and the order comment of the same Partita
(raw batch, Partita MED, Cliente MED, Polmoni ...).

The records are the same OrderRecord the older loaders build, so enrichment, Excel and Word
writers are untouched.  Nothing here is bound to a column *position*, and the columns are found
by what they hold: the Partita column is the one whose values are Partita of WINCOINT, the Articolo
column is the one that equals WINCOINT's Articolo for the same Partita, and so on.  The header
text is only a tie-breaker when the data alone cannot decide (e.g. two date columns), and a column
that cannot be located without guessing stops the conversion with a message naming the problem.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

import openpyxl

from calculate.raw_batch import LOT_CUSTOMER_CODES
from exporters.biglietti.fields import (
    _clean,
    _first_match,
    _kamal_kg,
    _key,
    _number,
    _order_number,
    _raw_batch_from_comment,
)
from exporters.biglietti.loaders import (
    _DEFAULT_KAMAL_NAME,
    _ERP_DUMP_CUSTOMER_CODES,
    KAMAL_CODE,
    _get,
    _machine_number_from_dispo_code,
    _master_data_customer_name,
    _read_sheet_rows,
)
from exporters.biglietti.records import OrderRecord

_MATCH_SHARE = 0.9          # a column "is" a field when it agrees with WINCOINT on this share of the matched rows
_PARTITA_SHARE = 0.5        # the Partita column: at least this share of its values exist in WINCOINT
_BAGNO_RE = re.compile(r"^[A-Za-z]\d{3,}$")          # T1732
_DATA_CELL_RE = re.compile(r"^\d{4,}$")


class BigliettiInputError(ValueError):
    """The two files cannot be combined: the message says what to fix."""


class MissingPartitaError(BigliettiInputError):
    """Partita of Data Biglietti that WINCOINT does not hold (WINCOINT must be updated)."""

    def __init__(self, partite: list[str]):
        self.partite = partite
        shown = ", ".join(partite[:25]) + (f" ... (+{len(partite) - 25})" if len(partite) > 25 else "")
        super().__init__(
            f"{len(partite)} Partita of Data Biglietti are not in WINCOINT: {shown}.\n\n"
            "WINCOINT holds every colour order not invoiced yet, so a Partita can not be missing: "
            "upload an updated WINCOINT file and convert again."
        )


def _ikey(value: Any) -> str:
    """A comparable text of an id-like cell: 160034, '160034 ' and 160034.0 are the same."""
    text = _clean(value)
    number = _number(text)
    if number is not None and float(number).is_integer():
        return str(int(number))
    return text.upper()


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


def _read_wincoint(path: Path) -> dict[str, dict[str, Any]]:
    """WINCOINT's order rows keyed by Partita, read by the same reader as the ERP order dump."""
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        sheet = next((n for n in wb.sheetnames if _key(n) in {"ordine", "sheet1"}), None)
        if sheet is None:
            raise BigliettiInputError('The WINCOINT file must contain a sheet "Sheet1" or "Ordine".')
        rows = _read_sheet_rows(wb[sheet])
    finally:
        wb.close()
    index: dict[str, dict[str, Any]] = {}
    clashes: list[str] = []
    for row in rows:
        partita = _ikey(_get(row, "Partita"))
        if not partita:
            continue
        previous = index.get(partita)
        if previous is None:
            index[partita] = row
            continue
        same = all(_clean(_get(previous, n)) == _clean(_get(row, n)) for n in ("Cliente", "Articolo", "Colore", "Descrizione aggiuntiva ordine"))
        if not same:
            clashes.append(partita)
    if clashes:
        raise BigliettiInputError("WINCOINT holds the same Partita on different orders: " + ", ".join(clashes[:20]))
    if not index:
        raise BigliettiInputError("WINCOINT has no rows with a Partita.")
    return index


# --------------------------------------------------------------------------- finding the columns
def _pick(field: str, candidates: list[int], hints: list[str], words: tuple[str, ...]) -> int:
    """The one column for ``field``; the header text narrows several candidates, never decides alone."""
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise BigliettiInputError(f"Data Biglietti: no column looks like {field}.")
    narrowed = [i for i in candidates if any(w == hints[i] or w in hints[i] for w in words)]
    if len(narrowed) == 1:
        return narrowed[0]
    names = ", ".join(f"#{i + 1} '{hints[i] or '?'}'" for i in candidates)
    raise BigliettiInputError(f"Data Biglietti: more than one column looks like {field} ({names}); it cannot be told which one is right.")


def locate_columns(hints: list[str], data: list[list[Any]], index: dict[str, dict[str, Any]]) -> dict[str, int]:
    """Column index of every field the tickets need, found from the data (see the module doc)."""
    from calculate.constants import MACHINE_CAPACITY_BY_NUMBER, MACHINE_NUMBER_BY_CODE

    width = len(hints)
    cols = [[row[i] for row in data] for i in range(width)]
    found: dict[str, int] = {}

    # Partita: the column whose values are Partita of WINCOINT.
    partita_candidates = []
    for i in range(width):
        values = [_ikey(v) for v in cols[i] if _clean(v)]
        if values and sum(v in index for v in values) / len(values) >= _PARTITA_SHARE:
            partita_candidates.append(i)
    found["partita"] = _pick("Partita", partita_candidates, hints, ("partita",))
    joined = [(r, index[_ikey(r[found["partita"]])]) for r in data if _ikey(r[found["partita"]]) in index]
    if not joined:
        raise BigliettiInputError("No Partita of Data Biglietti exists in WINCOINT.")

    def agreeing(extract: Callable[[dict], str], compare: Callable[[Any], str], skip: set[int]) -> list[int]:
        pairs = [(extract(w), w) for _r, w in joined]
        usable = [k for k, (value, _w) in enumerate(pairs) if value]
        if not usable:
            return []
        out = []
        for i in range(width):
            if i in skip:
                continue
            hits = sum(compare(joined[k][0][i]) == pairs[k][0] for k in usable)
            if hits / len(usable) >= _MATCH_SHARE:
                out.append(i)
        return out

    used = {found["partita"]}
    found["articolo"] = _pick("Articolo", agreeing(lambda w: _clean(_get(w, "Articolo")).upper(), lambda v: _clean(v).upper(), used), hints, ("articolo",))
    used.add(found["articolo"])
    found["colore"] = _pick("Colore (code)", agreeing(lambda w: _ikey(_get(w, "Colore")), _ikey, used), hints, ("colore",))
    used.add(found["colore"])
    if found["colore"] + 1 >= width:
        raise BigliettiInputError("Data Biglietti: the colour name must be in the column right after the colour code.")
    found["colore_nome"] = found["colore"] + 1          # the same rule the order file always had
    used.add(found["colore_nome"])
    found["ordine"] = _pick("Ordine", agreeing(lambda w: _order_number(_get(w, "Ordine")) if _clean(_get(w, "Ordine")) else "", _order_number, used), hints, ("ordine",))
    used.add(found["ordine"])

    # Dispo number + progressive: two neighbouring columns, the second one equal to WINCOINT's Riga.
    riga = agreeing(lambda w: _ikey(_get(w, "Riga")), _ikey, used)
    dispo_like = [
        i for i in range(width)
        if i not in used and all(_ikey(v).isdigit() and len(_ikey(v)) >= 5 for v in cols[i] if _clean(v))
        and any(_clean(v) for v in cols[i])
    ]
    pairs = [(d, d + 1) for d in dispo_like if d + 1 in riga]
    if len(pairs) == 1:
        found["dispo"], found["progressivo"] = pairs[0]
    else:
        found["dispo"] = _pick("Disposizione", [d for d, _p in pairs] or dispo_like, hints, ("disposizione", "dispo"))
        if found["dispo"] + 1 in riga:
            found["progressivo"] = found["dispo"] + 1
        else:
            found["progressivo"] = _pick("Progressivo (Dispo row)", [r for r in riga if r not in used], hints, ("progressivo",))
    used.update({found["dispo"], found["progressivo"]})
    used.update(riga)

    machine = [
        i for i in range(width) if i not in used
        and all(_number(v) is not None and int(_number(v)) in MACHINE_NUMBER_BY_CODE for v in cols[i] if _clean(v))
        and any(_clean(v) for v in cols[i])
    ]
    found["macchina"] = _pick("Macchina (machine code)", machine, hints, ("macchina",))
    used.add(found["macchina"])

    def one_machine_per_value(i: int) -> bool:
        """A bagno is run on ONE machine: every row sharing its value has the same machine code."""
        machines: dict[str, set[str]] = {}
        for row in data:
            machines.setdefault(_clean(row[i]), set()).add(_ikey(row[found["macchina"]]))
        return all(len(m) == 1 for m in machines.values())

    bagno = [
        i for i in range(width) if i not in used
        and all(_BAGNO_RE.match(_clean(v)) for v in cols[i] if _clean(v)) and all(_clean(v) for v in cols[i])
        and one_machine_per_value(i)
    ]
    found["bagno"] = _pick("Bagno (Ragg)", bagno, hints, ("ragg", "bagno"))
    used.add(found["bagno"])

    def cones_fit(i: int) -> bool:
        """Whole positive numbers whose total per bagno fits the capacity of that bagno's machine."""
        values = [_number(v) for v in cols[i]]
        if any(v is None or v <= 0 or float(v) != int(v) for v in values):
            return False
        totals: dict[str, float] = {}
        capacity: dict[str, int] = {}
        for row, value in zip(data, values):
            key = _clean(row[found["bagno"]])
            totals[key] = totals.get(key, 0) + value
            number = MACHINE_NUMBER_BY_CODE.get(int(_number(row[found["macchina"]])))
            capacity[key] = MACHINE_CAPACITY_BY_NUMBER.get(number, 0) if number is not None else 0
        return all(capacity[k] and totals[k] <= capacity[k] for k in totals)

    found["rocche"] = _pick("Qta Disposta (cones)", [i for i in range(width) if i not in used and cones_fit(i)], hints, ("qta disposta", "disposta"))
    used.add(found["rocche"])

    dates = [
        i for i in range(width) if i not in used
        and sum(isinstance(v, (datetime, date)) for v in cols[i]) >= len(data) * _MATCH_SHARE
    ]
    found["consegna"] = _pick("Data Richiesta (delivery)", dates, hints, ("richiesta", "consegna"))
    return found


# --------------------------------------------------------------------------- building the records
def load_biglietti_order(data_path: Path, wincoint_path: Path) -> tuple[list[OrderRecord], list[dict[str, Any]]]:
    """One OrderRecord per colour line of Data Biglietti, completed from WINCOINT.

    Same values as the order dump + Dispo-Bagno gave: Articolo, colour, order, Dispo, bagno, machine
    number, cones and delivery come from Data Biglietti; customer, comment (raw batch, MED fields,
    Polmoni) and the KAMAL quantity from WINCOINT.  Returns (records, []) -- there is no raw-yarn
    sheet any more: the weight comes from the Densita source, as before.
    Raises MissingPartitaError when a Partita is not in WINCOINT."""
    index = _read_wincoint(Path(wincoint_path))
    hints, data = _read_data_biglietti(Path(data_path))
    cols = locate_columns(hints, data, index)

    missing = [_ikey(r[cols["partita"]]) for r in data if _clean(r[cols["partita"]]) and _ikey(r[cols["partita"]]) not in index]
    if missing:
        raise MissingPartitaError(missing)

    result: list[OrderRecord] = []
    for row in data:
        if not _clean(row[cols["partita"]]):
            continue
        w = index[_ikey(row[cols["partita"]])]
        code = _clean(_get(w, "Cliente"))
        if code not in _ERP_DUMP_CUSTOMER_CODES:
            continue
        article = _clean(row[cols["articolo"]])
        additional = _clean(_get(w, "Descrizione aggiuntiva ordine"))
        if code in LOT_CUSTOMER_CODES:
            raw_batch = _raw_batch_from_comment(additional, code)
        else:
            raw_batch = _first_match(additional, r"PG[- ]*([0-9]+)")
        color_code = _clean(row[cols["colore"]])
        common = dict(
            customer_code=code,
            article=article,
            description=additional or article,
            additional_raw=additional,
            color_code=color_code,
            color_name=_clean(row[cols["colore_nome"]]) or color_code,
            order_no=_order_number(row[cols["ordine"]]),
            order_row=_clean(_get(w, "Riga")),
            colored_batch=_clean(row[cols["partita"]]),
            raw_batch=raw_batch,
            quantity_cones=_number(row[cols["rocche"]]),
            dispo=f"D-{int(_number(row[cols['dispo']])):08d}-{int(_number(row[cols['progressivo']])):03d}",
            bagno=_clean(row[cols["bagno"]]),
            delivery=row[cols["consegna"]],
            title=_clean(_get(w, "Descrizione")),
            machine=_machine_number_from_dispo_code(row[cols["macchina"]]),
        )
        if code == KAMAL_CODE:
            kg = _kamal_kg(_get(w, "Ordinata", "Assegnata"))
            result.append(OrderRecord(
                customer_name=_master_data_customer_name(KAMAL_CODE, _DEFAULT_KAMAL_NAME),
                raw_weight=kg, formato="7777", commento=additional, kg=kg, **common,
            ))
            continue
        result.append(OrderRecord(
            customer_name=_clean(_get(w, "__col2")) or ("MED" if code == "3004" else "ELVY"),
            raw_weight=None, **common,
        ))
    if not result:
        raise BigliettiInputError("No rows of customer 3004, 3009 or 3019 were found for the Partita of Data Biglietti.")
    return result, []
