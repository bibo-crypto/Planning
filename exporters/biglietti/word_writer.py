"""كتابة بيليتو الوورد (جدول لكل لون) وسطر العنوان.

جزء من حزمة exporters.biglietti (انظر ARCHITECTURE_AR.md). الواجهة القديمة
exporters/biglietti_exporter.py تعيد تصدير كل الأسماء من هنا."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Collection, Mapping

from exporters.biglietti.excel_writer import ticket_hidden_labels
from exporters.biglietti.fields import _clean, _number
from exporters.biglietti.records import OrderRecord
from exporters.biglietti.ticket_layout import (
    TicketLayout, _format_date, cell_texts, default_layout, header_text, layout_for_code,
)  # noqa: F401  (_format_date is re-exported by the biglietti_exporter facade)


def export_word(
    path: Path,
    template_path: Path,
    records: list[OrderRecord],
    stem: str = "",
    hidden_columns: Mapping[str, Collection[str]] | None = None,
    layouts: Mapping[str, TicketLayout] | None = None,
) -> None:
    """Create one Word file, one Biglietto page per order color.

    hidden_columns ({customer code: labels}) are the columns removed from the customer's Excel sheet (or kept empty)
    in the column picker: a ticket never prints them.  ``layouts`` ({customer code: TicketLayout}) says which field
    goes into which place of the template; without it each customer's saved layout is used (the default layout is
    the ticket as it has always been).  Nothing hidden (the default) prints the whole ticket.

    Uses python-docx (lxml-backed) instead of the stdlib ElementTree, and
    deep-copies the template's own table element rather than re-parsing a
    serialized copy. Both changes avoid the namespace-prefix rewriting that
    xml.etree.ElementTree does on round-trip, which is the most likely
    cause of Word's "unreadable content" repair prompt on the old output.
    """
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches

    # Keep the ticket pages in the same numeric Partita Col order as the
    # extracted Excel sheet.  MED source rows are not always delivered in
    # that order, so sorting only the workbook is not enough.
    records = sorted(
        records,
        key=lambda record: (
            _number(record.colored_batch) is None,
            _number(record.colored_batch) if _number(record.colored_batch) is not None else 0,
        ),
    )

    doc = Document(str(template_path))
    if not doc.tables:
        raise ValueError("Il modello Biglietti non contiene la tabella prevista.")

    # The template's own page margins (1in top/bottom) leave the ticket
    # table only ~0.05in of headroom before it spills its last 2-3 rows
    # onto a second page whenever a bilingual label wraps to 2 lines --
    # that's the "biglietto finishes outside its own page" issue. Trimming
    # the margins buys back room without touching row heights or fonts.
    for sect in doc.sections:
        sect.top_margin = Inches(0.5)
        sect.bottom_margin = Inches(0.5)

    template_tbl = doc.tables[0]._tbl
    body = doc.element.body
    template_tbl.getparent().remove(template_tbl)
    sect_pr = body.find(qn("w:sectPr"))

    def _insert(el) -> None:
        if sect_pr is not None:
            sect_pr.addprevious(el)
        else:
            body.append(el)

    for idx, record in enumerate(records):
        new_tbl = copy.deepcopy(template_tbl)
        hidden = ticket_hidden_labels(record.customer_code, (hidden_columns or {}).get(record.customer_code, ()))
        layout = (layouts or {}).get(record.customer_code) or layout_for_code(record.customer_code)
        _fill_ticket_table(new_tbl, record, qn, OxmlElement, stem, hidden, layout)
        for row in new_tbl.findall(qn("w:tr")):
            cant_split = OxmlElement("w:cantSplit")
            row.get_or_add_trPr().append(cant_split)
        _insert(new_tbl)
        if idx != len(records) - 1:
            p = OxmlElement("w:p")
            r = OxmlElement("w:r")
            br = OxmlElement("w:br")
            br.set(qn("w:type"), "page")
            r.append(br)
            p.append(r)
            _insert(p)

    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))


def _fill_ticket_table(
    tbl, r: OrderRecord, qn, OxmlElement, stem: str, hidden: Collection[str] = (), layout: TicketLayout | None = None,
) -> None:
    """Fill one ticket (a Word table of the Biglietti template) with an order record.

    Works on the raw WordprocessingML: each put(row, cell, text) clears the cell's
    runs, writes the text into the first run and applies the template's font size.
    The places and what they print come from the customer's layout (the default layout is the ticket as it has always
    been); hidden: the field labels that are not printed -- their places are written empty.
    """
    rows = tbl.findall(qn("w:tr"))
    layout = layout or default_layout("ELVY")

    def put(row: int, cell: int, text: Any) -> None:
        """Write text into cell number `cell` of row number `row` (both 1-based) of the ticket table: clears the cell's runs, writes the text into the first run and applies the template's font size."""
        try:
            c = rows[row - 1].findall(qn("w:tc"))[cell - 1]
        except IndexError:
            raise ValueError(f"The Biglietti template has no row {row}, cell {cell}: the ticket layout prints there.") from None
        for p in c.findall(".//" + qn("w:p")):
            for t in p.findall(".//" + qn("w:t")):
                t.text = ""
            first = p.find(".//" + qn("w:t"))
            if first is None:
                run = OxmlElement("w:r")
                first = OxmlElement("w:t")
                run.append(first)
                p.append(run)
            first.text = _clean(text)
            for run in p.findall(".//" + qn("w:r")):
                r_pr = run.find(qn("w:rPr"))
                if r_pr is None:
                    r_pr = OxmlElement("w:rPr")
                    run.insert(0, r_pr)
                size = r_pr.find(qn("w:sz"))
                if size is None:
                    size = OxmlElement("w:sz")
                    r_pr.append(size)
                size.set(qn("w:val"), "28")
            break

    for (row, cell), text in cell_texts(r, layout, hidden).items():
        put(row, cell, text)


def _ticket_header(r: OrderRecord, stem: str, hidden: Collection[str] = ()) -> str:
    """Top line of the ticket in the default layout (Cliente - Commento; MED adds Polmon and Cliente MED; EL KAMAL is
    Cliente - Consegna).  The header is per ticket, so it never inherits a batch/file suffix such as ``PG-X``."""
    from exporters.biglietti.ticket_layout import layout_for_code
    return header_text(r, layout_for_code(r.customer_code), hidden)
