"""Biglietti reads Data Biglietti ALONE: its Note column is the order comment, and the customer comes from the start of the
Articolo through Master Data > Articolo -> Cliente (no WINCOINT file)."""
import logging
from datetime import datetime

import openpyxl
import pytest

from exporters import biglietti_exporter as b
from exporters.biglietti.biglietti_source import BigliettiInputError, load_biglietti_data
from utility import master_data

# the real header of the export: two header rows that differ only in the repeated names (Descrizione Articolo / Colore)
HEADER = [
    "Sigla", "Disposizione", "Progressivo", "Riga Madre", "Lavorante", "Descrizione Lavorante", "Articolo",
    "Descrizione Articolo", "Famiglia", "Descrizione Famiglia", "Colore", "Descrizione Colore", "Partita", "Bagno",
    "Confezione", "Ordine", "Cliente", "Descrizione Cliente", "Lavorante Successivo", "Descrizione Lavorante Successivo",
    "Settimana", "Data Disposizione", "Data Richiesta", "Data Prevista Inizio WIP", "Data Prevista Fine WIP", "Saldo",
    "Qta Disposta", "Disposta Greggio", "Qta Prevista Rientro", "Qta Inviata Greggio", "Qta Rientrata", "Rientrata Greggio",
    "Rocche", "Resa", "Rilavorazione", "Sospesa", "Differenza", "Prezzo", "Stato Dispo", "Data Rilascio",
    "Raggruppamento Finissaggio", "Art.Componente", "Descrizione Articolo", "Col.Componente", "Descrizione Colore",
    "Data Effettiva Inizio Wip", "Data Effettiva Fine Wip", "Ragg", "Macchina", "Descrizione Macchina", "Note",
]
FIRST_HEADER = list(HEADER)
FIRST_HEADER[42], FIRST_HEADER[44] = "Descrizione Articolo2", "Descrizione Colore3"


def _row(article, colore, name, riga, partita, cones, bagno, machine, note, greggio=None, title="0070  120.00 2"):
    row = [None] * len(HEADER)
    values = {"Sigla": "D", "Disposizione": 505641, "Progressivo": riga, "Riga Madre": riga, "Articolo": article,
              "Descrizione Articolo": title, "Colore": colore, "Descrizione Colore": name, "Partita": partita, "Bagno": "OO",
              "Confezione": "RS", "Ordine": 5481, "Cliente": 0, "Data Richiesta": datetime(2027, 1, 18),
              "Qta Disposta": f"   {cones},00", "Disposta Greggio": f"   {greggio or cones + 1},24", "Rocche": "      ,00",
              "Ragg": bagno, "Macchina": machine, "Descrizione Macchina": f"{cones} Cones Delta Dyeing", "Note": note}
    for column, value in values.items():
        row[HEADER.index(column)] = value
    row[42] = title                                       # the second 'Descrizione Articolo' (of the component)
    return row


ROWS = [
    _row("C010877S", 598, "BLENDA", 1, 160342, 6, "T1968", 3301, "PG-160327-PM-X"),
    _row("C011020S", 601, "NERO", 2, 160343, 24, "T1969", 3310, "PG-X(837756)-PM-841129"),
    _row("C130027S", 304, "BLU", 3, 160344, 24, "T1970", 3310, "PG-X-PO-1500-2026"),
    _row("C170115S", 790351, "KAMAL RED", 4, 160345, 32, "T1971", 3306, "PG-159005-ORD.Nr.28-2026(LETTER 108)", greggio=31),
    _row("C150001S", 77, "SHARABATI GREEN", 5, 160346, 8, "T1972", 3301, "PG-1-X"),         # a customer with no tickets
    _row("C999001S", 78, "UNKNOWN", 6, 160347, 8, "T1973", 3301, "PG-2-X"),                   # an Articolo in no table row
]


def _data_biglietti(path, rows=ROWS, header=HEADER, first=None):
    wb = openpyxl.Workbook()
    wb.active.append(first or (FIRST_HEADER if header is HEADER else header))
    wb.active.append(header)
    for row in rows:
        wb.active.append(row)
    wb.save(path)
    return path


@pytest.fixture(autouse=True)
def isolated_master_data(tmp_path, monkeypatch):
    monkeypatch.setattr(master_data, "PATH", tmp_path / "master_data.json")
    master_data._delave_maps_cache.clear()


# ------------------------------------------------------------------ Master Data > Articolo -> Cliente
def test_master_data_starts_with_the_four_articolo_customer_rows():
    rows = master_data.load()["articolo_clients"]
    assert [(r["articolo"], r["cliente"], r["codice_cliente"]) for r in rows] == [
        ("C010, C011", "MED", "3004"), ("C13", "ELVY", "3009"), ("C17", "EL KAMAL", "3019"), ("C15", "SHARABATI", "3017")]


@pytest.mark.parametrize("articolo, expected", [
    ("C010877S", ("MED", "3004")), ("c011020s", ("MED", "3004")), ("C130027S", ("ELVY", "3009")),
    ("C170115S", ("EL KAMAL", "3019")), ("C150001S", ("SHARABATI", "3017")),
])
def test_the_customer_is_found_from_the_start_of_the_articolo(articolo, expected):
    found = master_data.customer_for_articolo(articolo)
    assert (found["cliente"], found["codice_cliente"]) == expected


@pytest.mark.parametrize("articolo", ["", None, "C999001S", "G010877S", "XC010"])
def test_an_articolo_that_starts_with_no_prefix_has_no_customer(articolo):
    assert master_data.customer_for_articolo(articolo) is None


def test_the_longest_prefix_wins_and_an_edited_table_is_used_at_once():
    data = master_data.load()
    data["articolo_clients"].append({"articolo": "C0109", "cliente": "OTHER", "codice_cliente": "3999"})
    master_data.save(data)
    assert master_data.customer_for_articolo("C010937S")["cliente"] == "OTHER"
    assert master_data.customer_for_articolo("C010877S")["cliente"] == "MED"


def test_a_prefix_cannot_belong_to_two_customers_and_every_field_is_required():
    rows = master_data.load()["articolo_clients"]
    assert "C13" in master_data.validate_articolo_client({"articolo": "C13, C14", "cliente": "X", "codice_cliente": "1"}, rows)
    assert master_data.validate_articolo_client({"articolo": "C13", "cliente": "ELVY", "codice_cliente": "3009"}, rows, editing_index=1) is None
    assert master_data.validate_articolo_client({"articolo": "", "cliente": "X", "codice_cliente": "1"}, rows)
    assert master_data.validate_articolo_client({"articolo": "C20", "cliente": "", "codice_cliente": "1"}, rows)
    assert master_data.validate_articolo_client({"articolo": "C20", "cliente": "X", "codice_cliente": "abc"}, rows)
    assert master_data.validate_articolo_client({"articolo": "C20", "cliente": "X", "codice_cliente": "3030"}, rows) is None


def test_an_existing_master_data_file_keeps_its_data_and_gets_the_new_table(tmp_path):
    (tmp_path / "master_data.json").write_text('{"customers": [{"code": "3004", "name": "MED CO"}]}', encoding="utf-8")
    data = master_data.load()
    assert data["customers"] == [{"code": "3004", "name": "MED CO"}] and len(data["articolo_clients"]) == 4


def test_master_data_page_has_the_articolo_cliente_table():
    from gui.tabs.master_data_tab import MasterDataTab
    assert MasterDataTab.SCHEMAS["Articolo -> Cliente"] == ("articolo_clients", ("articolo", "cliente", "codice_cliente"))


# ------------------------------------------------------------------ the loader
def test_every_value_comes_from_data_biglietti_alone(tmp_path):
    records, raw = load_biglietti_data(_data_biglietti(tmp_path / "d.xlsx"))
    assert raw == [] and [(r.customer_code, r.article) for r in records] == [
        ("3004", "C010877S"), ("3004", "C011020S"), ("3009", "C130027S"), ("3019", "C170115S")]
    med, med_pg, elvy, kamal = records
    assert (med.customer_name, med.color_code, med.color_name, med.order_no, med.order_row) == ("MED", "598", "BLENDA", "5481", "1")
    assert (med.colored_batch, med.raw_batch, med.quantity_cones) == ("160342", "160327", 6)       # the raw batch of the Note
    assert (med.dispo, med.bagno, med.machine) == ("D-00505641-001", "T1968", "11")                # Ragg, not the 'Bagno' OO
    assert med.delivery == datetime(2027, 1, 18) and med.additional_raw == "PG-160327-PM-X" and med.title == "0070 120.00 2"
    assert med_pg.raw_batch == "837756" and elvy.raw_batch == "" and elvy.additional_raw == "PG-X-PO-1500-2026"
    assert elvy.customer_name == "ELVY"
    assert kamal.raw_batch == "159005" and kamal.quantity_cones == 32 and kamal.commento == kamal.additional_raw
    assert all(r.kg is None and r.raw_weight is None for r in records)           # the KG comes from the Densita file, below


def test_the_customer_follows_master_data_not_a_fixed_list(tmp_path):
    data = master_data.load()
    data["articolo_clients"][1]["articolo"] = "C13, C99"          # the unknown Articolo of the file becomes ELVY's
    master_data.save(data)
    records, _ = load_biglietti_data(_data_biglietti(tmp_path / "d.xlsx"))
    assert [r.article for r in records if r.customer_code == "3009"] == ["C130027S", "C999001S"]


def test_rows_of_unknown_articoli_are_left_out_and_written_to_the_log(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        records, _ = load_biglietti_data(_data_biglietti(tmp_path / "d.xlsx"))
    assert all(r.article != "C999001S" for r in records)
    assert any("C999" in message for message in caplog.messages)
    assert all(r.customer_code != "3017" for r in records)           # SHARABATI has no tickets: left out, not an error


def test_no_row_of_a_supported_customer_stops_with_a_message_about_master_data(tmp_path):
    with pytest.raises(BigliettiInputError, match="Articolo -> Cliente"):
        load_biglietti_data(_data_biglietti(tmp_path / "d.xlsx", [ROWS[4], ROWS[5]]))


def test_a_file_without_the_note_column_is_refused_by_name(tmp_path):
    header = [h for h in HEADER if h != "Note"]
    rows = [r[:-1] for r in ROWS]
    with pytest.raises(BigliettiInputError, match="'Note'"):
        load_biglietti_data(_data_biglietti(tmp_path / "d.xlsx", rows, header=header))


def test_a_file_that_is_not_data_biglietti_is_refused(tmp_path):
    wb = openpyxl.Workbook()
    wb.active.append(["a", "b"])
    wb.active.append([1, 2])
    wb.save(tmp_path / "bad.xlsx")
    with pytest.raises(BigliettiInputError):
        load_biglietti_data(tmp_path / "bad.xlsx")


def test_the_machine_of_the_file_is_kept_by_enrichment(tmp_path):
    records, _ = load_biglietti_data(_data_biglietti(tmp_path / "d.xlsx"))
    b.enrich_records(records, "MED", keep_machine=True)
    assert [r.machine for r in records] == ["11", "12", "12", "9"]


def test_customer_records_filters_by_page_and_names_master_data_when_empty(tmp_path):
    from pipelines.create_conversion import customer_records
    path = _data_biglietti(tmp_path / "d.xlsx")
    for kind, count in (("med", 2), ("elvy", 1), ("el_kamal", 1)):
        assert len(customer_records(kind, path, None, data_biglietti_only=True)[0]) == count
    only_med = _data_biglietti(tmp_path / "m.xlsx", [ROWS[0]])
    with pytest.raises(ValueError, match="Articolo -> Cliente"):
        customer_records("elvy", only_med, None, data_biglietti_only=True)


def test_columns_are_found_by_their_header_not_by_their_position(tmp_path):
    import random
    expected = [vars(r) for r in load_biglietti_data(_data_biglietti(tmp_path / "d.xlsx"))[0]]
    for seed in range(6):
        random.seed(seed)
        units = [[i] for i in range(len(HEADER)) if i not in (10, 11)] + [[10, 11]]      # colour code + name stay side by side
        random.shuffle(units)
        perm = [i for unit in units for i in unit]
        first, header = [FIRST_HEADER[i] for i in perm], [HEADER[i] for i in perm]
        rows = [[row[i] for i in perm] for row in ROWS]
        assert [vars(r) for r in load_biglietti_data(_data_biglietti(tmp_path / f"s{seed}.xlsx", rows, header=header, first=first))[0]] == expected, perm


def test_the_kg_of_every_customer_comes_from_the_densita_file_by_raw_batch_times_cones(tmp_path):
    """MED, ELVY and EL KAMAL alike: net weight of the raw batch (Densita file) x the cones of Qta Disposta."""
    rows = [ROWS[0], ROWS[2], ROWS[3]]
    rows[1] = _row("C130027S", 304, "BLU", 3, 160344, 24, "T1970", 3310, "PG-159233-PO-1500-2026")        # ELVY with a raw batch
    records, _ = load_biglietti_data(_data_biglietti(tmp_path / "d.xlsx", rows))
    densita = {160327: {"peso_net": 0.5, "densita": 372, "color_tube": "RED"}, 159233: {"peso_net": 0.4, "densita": 380},
               159005: {"peso_net": 1.25, "densita": 365}}
    for record in records:
        b.enrich_records([record], {"3004": "MED", "3009": "ELVY", "3019": "EL_KAMAL"}[record.customer_code],
                         densita_map=densita, keep_machine=True)
    med, elvy, kamal = records
    assert (med.kg, med.quantity_cones, med.densita) == (3, 6, 372)                       # round(0.5 x 6)
    assert (elvy.kg, elvy.quantity_cones, elvy.densita) == (10, 24, 380)                  # round(0.4 x 24)
    assert (kamal.kg, kamal.quantity_cones, kamal.densita) == (40, 32, 365)               # 1.25 x 32 = 40


def test_a_raw_batch_that_is_not_in_the_densita_file_leaves_the_kg_empty(tmp_path):
    records, _ = load_biglietti_data(_data_biglietti(tmp_path / "d.xlsx", [ROWS[3]]))
    b.enrich_records(records, "EL_KAMAL", densita_map={1: {"peso_net": 1.0}}, keep_machine=True)
    assert records[0].kg is None
