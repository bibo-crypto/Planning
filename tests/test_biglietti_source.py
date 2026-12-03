"""Biglietti page inputs: Data Biglietti (Dispo export) + WINCOINT -> the same OrderRecord the older inputs gave."""
import random
from datetime import datetime

import openpyxl
import pytest

from exporters import biglietti_exporter as b
from exporters.biglietti.biglietti_source import BigliettiInputError, MissingPartitaError, load_biglietti_order
from tests.test_report_fixes import ERP_HEADERS

DATA_HEADER = [
    "Sigla", "Disposizione", "Progressivo", "Riga Madre", "Lavorante", "Articolo", "Colore", "Descrizione Colore",
    "Partita", "Ordine", "Cliente", "Data Disposizione", "Data Richiesta", "Qta Disposta", "Disposta Greggio",
    "Bagno", "Ragg", "Macchina", "Descrizione Macchina",
]
# (customer, article, colour code, colour name, riga, partita, cones, bagno, machine code, comment)
LINES = [
    (3004, "C010937S", 343, "CASPIO", 1, 160001, 56, "T1001", 3302, "PG-159233-PM-841128-URGENTE"),
    (3004, "C010937S", 344, "NERO", 2, 160002, 72, "T1002", 3307, "PG-X(837756)-PM-841129"),
    (3009, "C130027S", 304, "BLU", 3, 160003, 24, "T1003", 3310, "PG-X-PO-1500-2026"),
    (3019, "C170115S", 790351, "KAMAL RED", 4, 160004, 32, "T1004", 3306, "PG-159005-ORD.Nr.28-2026(LETTER 108)"),
]


def _wincoint(path, lines=LINES, extra=()):
    rows = [ERP_HEADERS, ERP_HEADERS]
    for code, article, colore, name, riga, partita, cones, _bagno, _machine, comment in lines:
        row = [None] * len(ERP_HEADERS)
        row[0], row[1], row[2], row[5], row[6] = code, f"CLIENT {code}", article, colore, name
        row[9], row[10], row[14], row[18] = "0/005461", riga, datetime(2026, 8, 27), partita
        row[19], row[29] = f"   {cones},00", comment
        rows.append(row)
    for row in extra:
        rows.append(row)
    wb = openpyxl.Workbook()
    wb.active.title = "Sheet1"
    for r in rows:
        wb.active.append(r)
    wb.save(path)
    return path


def _data_rows(lines=LINES):
    rows = []
    for _code, article, colore, name, riga, partita, cones, bagno, machine, _comment in lines:
        rows.append([
            "D", 505621, riga, riga, 900901, article, colore, name, partita, 5461, 0,
            datetime(2026, 11, 23), datetime(2026, 12, 6), f"   {cones},00", f"   {cones + 1},50",
            "OO", bagno, machine, f"{cones} Cones Delta Dyeing",
        ])
    return rows


def _data_biglietti(path, rows=None, perm=None, header_rows=2):
    rows = _data_rows() if rows is None else rows
    perm = perm or list(range(len(DATA_HEADER)))
    wb = openpyxl.Workbook()
    for _ in range(header_rows):
        wb.active.append([DATA_HEADER[i] for i in perm])
    for r in rows:
        wb.active.append([r[i] for i in perm])
    wb.save(path)
    return path


def test_every_value_comes_from_its_source(tmp_path):
    records, raw = load_biglietti_order(_data_biglietti(tmp_path / "d.xlsx"), _wincoint(tmp_path / "w.xlsx"))
    assert raw == [] and [r.customer_code for r in records] == ["3004", "3004", "3009", "3019"]
    med, med_lot, elvy, kamal = records
    assert (med.article, med.color_code, med.color_name, med.order_no, med.order_row) == ("C010937S", "343", "CASPIO", "5461", "1")
    assert (med.colored_batch, med.raw_batch, med.quantity_cones) == ("160001", "159233", 56)
    assert (med.dispo, med.bagno, med.machine) == ("D-00505621-001", "T1001", "10")      # machine NUMBER of code 3302
    assert med.delivery == datetime(2026, 12, 6) and med.customer_name == "CLIENT 3004"
    assert med.additional_raw == "PG-159233-PM-841128-URGENTE"
    assert med_lot.raw_batch == "837756"                # MED's own lot, kept as before (the row waits in PG-X)
    assert elvy.raw_batch == "" and elvy.additional_raw == "PG-X-PO-1500-2026"
    assert kamal.raw_batch == "159005" and kamal.raw_weight == 32 and kamal.kg == 32   # WINCOINT's Ordinata, read by the same Kamal KG rule as before


def test_columns_are_found_by_content_not_by_position(tmp_path):
    expected = load_biglietti_order(_data_biglietti(tmp_path / "d.xlsx"), _wincoint(tmp_path / "w.xlsx"))[0]
    for seed in range(6):
        random.seed(seed)
        units = [[i] for i in range(len(DATA_HEADER)) if i not in (6, 7, 1, 2)] + [[6, 7], [1, 2]]   # colour code + name, Dispo + row stay side by side
        random.shuffle(units)
        perm = [i for unit in units for i in unit]
        got = load_biglietti_order(_data_biglietti(tmp_path / f"s{seed}.xlsx", perm=perm), tmp_path / "w.xlsx")[0]
        assert [vars(r) for r in got] == [vars(r) for r in expected], perm


def test_a_partita_missing_from_wincoint_stops_with_a_warning(tmp_path):
    rows = _data_rows() + [["D", 505621, 5, 5, 900901, "C010937S", 345, "ROSSO", 169999, 5461, 0,
                            datetime(2026, 11, 23), datetime(2026, 12, 6), "    24,00", "    25,00", "OO", "T1005", 3310, "24 Cones"]]
    with pytest.raises(MissingPartitaError) as caught:
        load_biglietti_order(_data_biglietti(tmp_path / "d.xlsx", rows), _wincoint(tmp_path / "w.xlsx"))
    assert caught.value.partite == ["169999"] and "upload an updated WINCOINT" in str(caught.value)


def test_a_file_that_is_not_data_biglietti_is_refused_not_guessed(tmp_path):
    wb = openpyxl.Workbook()
    wb.active.append(["a", "b"])
    wb.active.append([1, 2])
    wb.save(tmp_path / "bad.xlsx")
    with pytest.raises(BigliettiInputError):
        load_biglietti_order(tmp_path / "bad.xlsx", _wincoint(tmp_path / "w.xlsx"))


def test_the_machine_of_the_file_is_kept_by_enrichment(tmp_path):
    records, _ = load_biglietti_order(_data_biglietti(tmp_path / "d.xlsx"), _wincoint(tmp_path / "w.xlsx"))
    b.enrich_records(records, "MED", keep_machine=True)
    assert [r.machine for r in records] == ["10", "7", "12", "9"]
    b.enrich_records(records, "MED")                    # the older inputs: worked out from the cones of each bagno
    assert [r.machine for r in records] == [b._machine_for_count(r.quantity_cones, extra=b.MACHINE_SIZE_TABLE_MED_EXTRA) for r in records]


def test_same_records_as_the_order_dump_plus_dispo_file(tmp_path):
    """The older inputs (ERP dump + Dispo-Bagno) and the new ones give the same ticket data."""
    lines = [l for l in LINES if l[0] in (3004, 3009)]
    dump = _wincoint(tmp_path / "dump.xlsx", lines)
    header = ["Dispo", "Field1", "Field2", "Field3", "Articolo", "Colore", "Field5", "Field8", "Field9", "Field10", "Field11", "Field14"]
    dispo = openpyxl.Workbook()
    dispo.active.title = "Sheet1"
    for row in (header, header, *[(f"D-00505621-{l[4]:03d}", 1, l[7], l[8], l[1], str(l[2]), "X", "OO", 1, l[6], "KG", "003004") for l in lines]):
        dispo.active.append(list(row))
    dispo.save(tmp_path / "dispo.xlsx")
    old, _ = b.load_order(dump, tmp_path / "dispo.xlsx")
    new, _ = load_biglietti_order(_data_biglietti(tmp_path / "d.xlsx", _data_rows(lines)), dump)
    for customer in ("MED", "ELVY"):
        o = [r for r in old if r.customer_code == ("3004" if customer == "MED" else "3009")]
        n = [r for r in new if r.customer_code == ("3004" if customer == "MED" else "3009")]
        b.enrich_records(o, customer)
        b.enrich_records(n, customer, keep_machine=True)
        for a, c in zip(o, n):
            for attr in ("customer_code", "customer_name", "article", "color_code", "color_name", "order_no", "order_row", "colored_batch",
                         "raw_batch", "quantity_cones", "dispo", "bagno", "machine", "commento", "additional_raw", "partita_med", "cliente_med", "title"):
                assert getattr(a, attr) == getattr(c, attr), (customer, attr)
