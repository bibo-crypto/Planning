"""
ordine_kamal.py
Builds "Ordine Kamal" rows from parsed Kamal order-letter rows
(kamal_parser.KamalOrderRow), matching each colour's Articolo (C170xxxx)
via its Titolo ("نمرة الغزل") against the DFM reference -- Kamal's PDFs
don't carry an Article No column the way Elvy's do.

Column structure mirrors OrdiniElvyRow exactly (same order, same fixed
defaults) with only CLIENTE changed to Kamal's code -- COLORE holds the
COLOREDFM code, same convention as Elvy's own "COLORE" column, not a text
colour name.

COMMENTO format (legacy): "PG-X-ORD.nr.<year>(LETTER <reply no>)".
When the operator enables the optional order number, the format becomes
"PG-X-ORD.Nr.<order no>-<year>-(LETTER <reply no>)". X gets replaced with
the matched raw yarn Partita the same way as Elvy orders, via
ordini_elvy.match_raw_yarn().
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import re

from calculate.abbina_calculator import (
    MACHINE_CAPACITIES,
    MACHINE_CODES,
    _smallest_fitting_machine,
    plan_machine_batches,
    split_into_batches,
)
from calculate.bagno import sequence_bagno
from parsers.dfm_lookup import find_articolo_by_titolo, lookup_dfm_color_by_name
from parsers.kamal_parser import KamalOrderRow
from pipelines.ordini_elvy import (
    CONSEGNA_LEAD_DAYS,
    LAVORANTE_CODE,
    LAVORANTE_SUCCESSIVO_CODE,
    SIGLA_DISPO_CODE,
    STOCK_MAG_CODE,
)
from utility.utils import clean_text, logger

CLIENTE_CODE = 3019

# A colour whose total is bigger than the largest machine is split over the FEWEST machines: the largest machine is taken off
# (1056 -> 672, the remaining 384 goes to the smallest machine that holds it) and a line that straddles two machines becomes two
# lines.  False restores the earlier behaviour (whole lines in order, each batch up to the largest machine).
SPLIT_OVER_FEWEST_MACHINES = True
KAMAL_ARTICLE_PREFIX = "C170"


@dataclass
class OrdineKamalRow:
    """One derived row for the "Ordine Kamal" sheet -- same column set as
    OrdiniElvyRow, same order, same fixed-field defaults."""
    cliente: int = CLIENTE_CODE
    articolo_delta: str = ""
    coloredfm: str = ""            # "COLORE" column -- the COLOREDFM code, same as Elvy
    peso_kg: float = 0.0           # "Q.TA" column -- weight in kg for Kamal (agreed)
    data_consegna: datetime | None = None
    commento: str = ""
    abbina: str = ""
    lavorante: int = LAVORANTE_CODE
    lavorante_successivo: int = LAVORANTE_SUCCESSIVO_CODE
    data_riconsegna: datetime | None = None
    stock_mag: int = STOCK_MAG_CODE
    sigla_dispo: str = SIGLA_DISPO_CODE
    bagno_proposto: str = ""
    macchina: int | None = None
    sender_msg_no: str = ""        # "رقم رسالة الخام" -- used to match Lotto in LOTTI
    batch_no: int = 0              # machine batch of its colour group (0 = first)
    colore_name: str = ""          # "اللون" -- Kamal's own colour label, used as the
                                    # GRUPPO MACCHINA grouping key when COLOREDFM is blank
    titolo: str = ""               # yarn count; grouped by /1 versus /2 class
    order_no: str = ""              # optional operator-supplied order number
    source_row_index: int = -1       # raw Kamal row that produced this ERP row

    @property
    def quantity_cones(self) -> float:
        """Compatibility alias for the shared ERP writer/matching helpers.

        Kamal requests are measured in kilograms, but the common Ordini
        helpers use ``quantity_cones`` as their quantity field.  Exposing the
        alias keeps the shared header mapping intact without changing the
        Kamal workbook's public ``peso_kg`` field.
        """
        return self.peso_kg


def _titolo_group(value: str) -> str:
    """Return the machine-group class for a Kamal yarn count.

    Kamal's rule is based on the number of plies, not the full yarn count:
    ``50/1``, ``96/1`` and ``70/1`` may share a colour machine, while any
    ``/2`` count belongs to a separate group.  Unknown formats remain exact
    values so they are never merged accidentally.
    """
    normalised = re.sub(r"\s+", "", clean_text(value)).casefold()
    match = re.search(r"/(1|2)$", normalised)
    if match:
        return f"plies/{match.group(1)}"
    return f"exact/{normalised}"


def machine_batch_key(row: OrdineKamalRow):
    """Rows with the same key are dyed together in one machine batch (one colour); None = a row with no colour group."""
    key = _machine_group_key(row)
    return None if key is None else (key, row.batch_no)


def _machine_group_key(row: OrdineKamalRow) -> tuple[str, str, str] | None:
    """
    Grouping key used to sum weight and pick a machine for GRUPPO MACCHINA.

    COLOREDFM plus the Titolo ply class is the primary key. When a row has no COLOREDFM (blank),
    fall back to grouping by Colore ("اللون", Kamal's own colour label)
    plus the Titolo ply class instead of skipping the row -- rows sharing the
    same Colore and ply class still get their Peso (kg) summed together and rounded to one
    machine; a group that appears on its own is rounded using its own weight. Rows
    with neither COLOREDFM nor Colore have no grouping key and are left
    unassigned. This deliberately prevents, for example, 50/1 and 100/2
    from sharing a machine even when their colour code is identical.
    """
    color = clean_text(row.coloredfm)
    titolo = _titolo_group(row.titolo)
    if color:
        return ("coloredfm", color, titolo)
    colore = clean_text(row.colore_name)
    if colore:
        return ("colore", colore, titolo)
    return None


def assign_ordine_kamal_machines(rows: list[OrdineKamalRow]) -> None:
    """Assign GRUPPO MACCHINA consistently for workbook and ERP exports."""
    # A single PDF line may itself exceed the largest machine.  Expand that
    # line into the fewest possible machine-sized ERP rows before grouping.
    # For example, 1056 becomes 672 + 384 (not 672 + 192 + 192).
    _expand_oversized_rows(rows)

    # Only consecutive rows with the same colour/count class belong to one
    # group.  A later occurrence of the same colour starts a new group after
    # any intervening colour, matching the PDF's physical row order.
    groups: list[list[OrdineKamalRow]] = []
    current_key: tuple[str, str, str] | None = None
    current_group: list[OrdineKamalRow] = []
    for row in rows:
        key = _machine_group_key(row)
        if key is None:
            if current_group:
                groups.append(current_group)
                current_group = []
            current_key = None
            continue
        if current_group and key != current_key:
            groups.append(current_group)
            current_group = []
        current_key = key
        current_group.append(row)
    if current_group:
        groups.append(current_group)

    extras: dict[int, list[OrdineKamalRow]] = {}
    for group in groups:
        total = sum(r.peso_kg or 0.0 for r in group)
        if SPLIT_OVER_FEWEST_MACHINES and total > MACHINE_CAPACITIES[-1] + 1e-9:
            extras.update(_split_over_fewest_machines(group))
        else:
            _assign_whole_lines(group)
    if extras:                       # a line that straddled two machines is now two lines, right after each other
        rows[:] = [piece for row in rows for piece in [row, *extras.get(id(row), [])]]


def _assign_whole_lines(group: list[OrdineKamalRow]) -> None:
    """Lines in order, a batch never above the largest machine, each batch on its smallest fitting machine."""
    batch_ids = split_into_batches([r.peso_kg for r in group])
    for batch in sorted(set(batch_ids)):
        batch_rows = [r for r, b in zip(group, batch_ids) if b == batch]
        capacity = _smallest_fitting_machine(sum(r.peso_kg or 0.0 for r in batch_rows))
        for r in batch_rows:
            r.macchina = MACHINE_CODES.get(capacity)
            r.abbina = f"Machine {capacity} Cones"
            r.batch_no = batch


def _split_over_fewest_machines(group: list[OrdineKamalRow]) -> dict[int, list[OrdineKamalRow]]:
    """Fill the machines of ``plan_machine_batches`` one after the other; returns {id(line): the extra lines it was split into}."""
    total = round(sum(r.peso_kg or 0.0 for r in group), 6)
    plan = plan_machine_batches(total)
    loads = plan[:-1] + [round(total - sum(plan[:-1]), 6)]            # every machine but the last is full; the last takes the rest
    extras: dict[int, list[OrdineKamalRow]] = {}
    slot, room = 0, loads[0]
    for row in group:
        need = round(row.peso_kg or 0.0, 6)
        pieces = []
        while True:
            take = min(need, room) if need > 0 else 0.0
            if need > 0 and take <= 1e-9 and slot < len(plan) - 1:     # this machine is full: next one
                slot, room = slot + 1, loads[slot + 1]
                continue
            piece = row if not pieces else replace(row)
            piece.peso_kg = round(take, 6) if (need - take) > 1e-9 else round(need, 6)
            piece.macchina = MACHINE_CODES.get(plan[slot])
            piece.abbina = f"Machine {plan[slot]} Cones"
            piece.batch_no = slot
            pieces.append(piece)
            room = round(room - piece.peso_kg, 6)
            need = round(need - piece.peso_kg, 6)
            if need <= 1e-9:
                break
            slot, room = min(slot + 1, len(plan) - 1), loads[min(slot + 1, len(plan) - 1)]
        if len(pieces) > 1:
            extras[id(row)] = pieces[1:]
            logger.info("Ordine Kamal: a line of %s kg is split over %d machines (%s)", sum(p.peso_kg for p in pieces), len(pieces),
                        ", ".join(f"{p.peso_kg:g} kg on {p.abbina}" for p in pieces))
    return extras


def _expand_oversized_rows(rows: list[OrdineKamalRow]) -> None:
    """Split an individual oversized row into the minimum number of rows.

    The largest capacity is always used first.  The final remainder may be
    smaller than the smallest machine; the normal machine selector then picks
    the smallest capacity that can hold it.  This preserves the requested
    1056 -> 672 + 384 allocation while keeping all other grouping rules intact.
    """
    largest = MACHINE_CAPACITIES[-1]
    expanded: list[OrdineKamalRow] = []
    for row in rows:
        quantity = float(row.peso_kg or 0.0)
        if quantity <= largest:
            expanded.append(row)
            continue

        remainder = quantity
        while remainder > largest:
            expanded.append(replace(row, peso_kg=largest))
            remainder -= largest
        if remainder > 0:
            expanded.append(replace(row, peso_kg=remainder))
    rows[:] = expanded


def assign_bagno_prepostato(rows: list[OrdineKamalRow], first_bagno: str | None) -> None:
    """Fill BAGNO PREPOSTO from the operator's "First bagno" (e.g. "T1200").

    Same principle as Ordine MED, with Kamal's own grouping: every row that
    shares a COLOREDFM (or, when that is blank, the same Colore) is dyed in
    ONE machine batch -- wherever it sits in the letter -- so that is one
    bath.  Baths are numbered in order of first appearance; the first row of
    a bath stays blank (the ERP numbers it) and every further row carries
    the bath number.  A row with neither COLOREDFM nor Colore has no machine
    batch, so it is a bath of its own (takes one number, stays blank).

    Call it AFTER assign_ordine_kamal_machines(), so both use the same key.
    An empty first_bagno clears the column; a malformed one raises ValueError.
    """
    values = sequence_bagno(
        [None if _machine_group_key(r) is None else (_machine_group_key(r), r.batch_no) for r in rows],
        first_bagno,
    )
    for row, value in zip(rows, values):
        row.bagno_proposto = value


def resolve_kamal_colours(rows: list[KamalOrderRow], dfm_c170_entries: list[dict]) -> int:
    """Look every row's colour NAME up in the DFM (C170) and, when found, take
    COLOREDFM and the colour name from DFM -- in place, so the raw sheet, the
    Ordine Kamal sheet and the ERP file all agree.

    Not found: the PDF's own name stays, and COLOREDFM stays as the PDF gave it
    (blank in practice) for manual entry -- nothing is guessed.  Safe to call
    twice: a name already taken from DFM resolves to itself.
    Returns how many rows were resolved from DFM.
    """
    resolved = 0
    missing: list[str] = []
    for r in rows:
        name = clean_text(r.colore_name)
        if not name:
            continue
        articolo = find_articolo_by_titolo(dfm_c170_entries, r.titolo) if r.titolo else ""
        code, dfm_name = lookup_dfm_color_by_name(name, dfm_c170_entries, articolo)
        if code:
            r.coloredfm, r.colore_name = code, dfm_name
            resolved += 1
        elif name not in missing:
            missing.append(name)
    if missing:
        logger.warning("Ordine Kamal: %d colour name(s) not found in DFM: %s", len(missing), ", ".join(missing))
    return resolved


def build_ordine_kamal_rows(
    rows: list[KamalOrderRow],
    dfm_c170_entries: list[dict],
    order_no: str | None = None,
) -> list[OrdineKamalRow]:
    """
    dfm_c170_entries: dfm_lookup.load_dfm_entries_by_prefix("C170") --
    passed in rather than loaded here so the caller only loads it once per
    conversion run.
    """
    resolve_kamal_colours(rows, dfm_c170_entries)

    # Dates are written as real Excel dates -- midnight, no time of day.
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    data_consegna_dt = today + timedelta(days=CONSEGNA_LEAD_DAYS)
    data_riconsegna_dt = data_consegna_dt - timedelta(days=1)

    out: list[OrdineKamalRow] = []
    unmatched = 0

    for r in rows:
        articolo = find_articolo_by_titolo(dfm_c170_entries, r.titolo) if r.titolo else ""
        if r.titolo and not articolo:
            unmatched += 1

        year = _extract_year(r.order_date)
        supplied_order_no = clean_text(order_no)
        if supplied_order_no:
            commento = f"PG-X-ORD.Nr.{supplied_order_no}-{year}-(LETTER {clean_text(r.reply_no)})"
        else:
            commento = f"PG-X-ORD.nr.{year}(LETTER {clean_text(r.reply_no)})"

        out.append(OrdineKamalRow(
            articolo_delta=articolo,
            coloredfm=r.coloredfm,
            peso_kg=r.peso_kg,
            data_consegna=data_consegna_dt,
            commento=commento,
            data_riconsegna=data_riconsegna_dt,
            sender_msg_no=clean_text(r.sender_msg_no),
            colore_name=clean_text(r.colore_name),
            titolo=clean_text(r.titolo),
            order_no=supplied_order_no,
            source_row_index=len(out),
        ))

    if unmatched:
        logger.warning("Ordine Kamal: %d row(s) had a Titolo but no matching C170 Articolo in DFM", unmatched)

    return out


def match_by_lotto(rows: list[OrdineKamalRow], lotti_summary) -> int:
    """
    Fills in the Partita number in place of "X" in "PG-X-..." by matching
    each row's sender_msg_no (Kamal's own "رقم رسالة الخام") against the
    Lotto column in the LOTTI reference (lotti_logic.summarize_by_partita()
    output: columns partita, lotto) -- this is Kamal's own deterministic
    reference for which raw yarn batch to use, so it takes priority over
    quantity-based matching (ordini_elvy.match_raw_yarn).
    Returns how many rows were matched.
    """
    if lotti_summary is None or lotti_summary.empty:
        return 0

    lotto_to_partita: dict[str, str] = {}
    for _, r in lotti_summary.iterrows():
        lotto_to_partita.setdefault(str(r["lotto"]).strip(), str(r["partita"]).strip())

    matched = 0
    for row in rows:
        if "PG-X" not in (row.commento or ""):
            continue
        msg_no = clean_text(row.sender_msg_no)
        if not msg_no:
            continue
        partita = lotto_to_partita.get(msg_no)
        if partita:
            row.commento = row.commento.replace("PG-X", f"PG-{partita}")
            matched += 1

    return matched


def _extract_year(order_date: str) -> str:
    for part in clean_text(order_date).replace("-", "/").split("/"):
        if len(part) == 4 and part.isdigit():
            return part
    return str(datetime.now().year)
