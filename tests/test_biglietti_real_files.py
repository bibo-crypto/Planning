"""The real Data Biglietti exports of the three customers (tests/fixtures/data_biglietti_*.xlsx).

Every expected value is read straight from the cells of the file by the test itself, so the loader is checked against the
file and not against its own code.  The conversion is then run end to end (Excel, Word, Filato) on each file."""
import re
from datetime import datetime
from pathlib import Path

import openpyxl
import pytest

from exporters.biglietti.biglietti_source import load_biglietti_data
from pipelines.create_conversion import CommonSources, ConversionRequest, convert_customer
from tests.test_create_pages import _template
from utility import master_data

FIXTURES = Path(__file__).parent / "fixtures"
FILES = {  # file, customer code, kind of the Biglietti page, customer name
    "med": ("data_biglietti_med.xlsx", "3004", "med", "MED"),
    "elvy": ("data_biglietti_elvy.xlsx", "3009", "elvy", "ELVY"),
    "kamal": ("data_biglietti_kamal.xlsx", "3019", "el_kamal", "EL KAMAL"),
}


@pytest.fixture(autouse=True)
def isolated_master_data(tmp_path, monkeypatch):
    from exporters.biglietti import ticket_layout
    from utility import column_selection
    monkeypatch.setattr(master_data, "PATH", tmp_path / "master_data.json")
    monkeypatch.setattr(column_selection, "COLUMN_SELECTION_FILE", tmp_path / "column_selection.json")
    monkeypatch.setattr(ticket_layout, "TICKET_LAYOUT_FILE", tmp_path / "ticket_layout.json")


def _cells(path):
    """[{header: value}] of the data rows, read with openpyxl from the second header row (the repeated names are real)."""
    ws = openpyxl.load_workbook(path, data_only=True).worksheets[0]
    rows = [list(row) for row in ws.iter_rows(values_only=True)]
    header = rows[1]
    return [dict(zip(header, row)) for row in rows[2:] if any(v is not None for v in row)]


def _text_number(value):
    return float(str(value).replace(",", ".").strip())


@pytest.mark.parametrize("key", FILES)
def test_the_loader_reads_every_row_of_the_real_file_as_the_file_says(key):
    name, code, _kind, customer = FILES[key]
    path = FIXTURES / name
    source = _cells(path)
    records, raw = load_biglietti_data(path)
    assert raw == [] and len(records) == len(source) > 0
    assert {r.customer_code for r in records} == {code} and {r.customer_name for r in records} == {customer}
    for row, record in zip(source, records):
        note = row["Note"]
        assert record.article == row["Articolo"]
        assert record.colored_batch == str(row["Partita"]) and record.color_code == str(row["Colore"])
        assert record.bagno == row["Ragg"] and re.fullmatch(r"[A-Z]\d{3,}", record.bagno)       # Ragg, not the 'Bagno' column
        assert record.quantity_cones == int(_text_number(row["Qta Disposta"]))
        assert record.additional_raw == note and record.delivery == row["Data Richiesta"]
        assert record.dispo == f"D-{int(row['Disposizione']):08d}-{int(row['Progressivo']):03d}"
        assert record.order_no == str(row["Ordine"]) and record.order_row == str(row["Progressivo"])
        match = re.match(r"PG-(1\d+)", note)
        assert record.raw_batch == (match.group(1) if match else "")                            # PG-X names no raw batch
        assert record.kg is None and record.raw_weight is None                                  # the KG comes from Densita


def test_the_elvy_file_has_two_rows_waiting_in_pg_x():
    records, _ = load_biglietti_data(FIXTURES / "data_biglietti_elvy.xlsx")
    assert [r.raw_batch for r in records] == ["159905", "159905", "159398", "", ""]


@pytest.mark.parametrize("key", FILES)
def test_the_real_file_converts_to_excel_and_word(key, tmp_path):
    name, code, kind, _customer = FILES[key]
    (tmp_path / "filato").mkdir()
    request = ConversionRequest(kind=kind, data_path=FIXTURES / name, dispo_path=None, template=_template(tmp_path / "T.docx"),
                                output_dir=tmp_path, filato_dir=tmp_path / "filato", data_biglietti_only=True)
    result = convert_customer(request, CommonSources())
    source = _cells(FIXTURES / name)
    assert result.tickets == len(source)
    assert any(f.suffix == ".xlsx" for f in result.files) and any(f.suffix == ".docx" for f in result.files)
    sheet = openpyxl.load_workbook(next(f for f in result.files if f.suffix == ".xlsx")).worksheets[0]
    assert sheet.max_row == len(source) + 1
    headers = [c.value for c in sheet[1]]
    assert [row[headers.index("Partita Col")] for row in sheet.iter_rows(min_row=2, values_only=True)] == [str(r["Partita"]) for r in source]


def test_kg_of_elvy_and_kamal_comes_from_the_densita_file_by_raw_batch(tmp_path):
    densita = {159905: {"peso_net": 0.5, "densita": 372}, 159398: {"peso_net": 0.4, "densita": 380},
               160175: {"peso_net": 1.25, "densita": 365}, 160174: {"peso_net": 1.0, "densita": 360},
               160176: {"peso_net": 1.1, "densita": 361}, 160179: {"peso_net": 0.9, "densita": 359}}
    for key, expected in (("elvy", {"D-00505636-001": 192, "D-00505636-003": 154, "D-00505636-004": None}),
                          ("kamal", {"D-00505630-001": 840, "D-00505630-006": 79, "D-00505630-009": 227})):
        name, _code, kind, _customer = FILES[key]
        out = tmp_path / key
        (out / "filato").mkdir(parents=True)
        request = ConversionRequest(kind=kind, data_path=FIXTURES / name, dispo_path=None, template=_template(out / "T.docx"),
                                    output_dir=out, filato_dir=out / "filato", data_biglietti_only=True, hidden_columns={})
        result = convert_customer(request, CommonSources(densita_map=densita))
        sheet = openpyxl.load_workbook(next(f for f in result.files if f.suffix == ".xlsx")).worksheets[0]
        headers = [c.value for c in sheet[1]]
        kg = {row[0]: row[headers.index("KG")] for row in sheet.iter_rows(min_row=2, values_only=True)}
        for dispo, value in expected.items():
            assert (int(kg[dispo]) if kg[dispo] not in (None, "") else None) == value, (key, dispo)


def test_kamal_quantities_are_empty_by_default_and_the_elvy_pg_x_rows_go_to_the_filato_file(tmp_path):
    from utility import column_selection
    (tmp_path / "k" / "filato").mkdir(parents=True)
    request = ConversionRequest(kind="el_kamal", data_path=FIXTURES / "data_biglietti_kamal.xlsx", dispo_path=None,
                                template=_template(tmp_path / "k" / "T.docx"), output_dir=tmp_path / "k",
                                filato_dir=tmp_path / "k" / "filato", data_biglietti_only=True,
                                hidden_columns=column_selection.load_hidden("biglietti_el_kamal"))   # EL KAMAL's default
    result = convert_customer(request, CommonSources())
    sheet = openpyxl.load_workbook(next(f for f in result.files if f.suffix == ".xlsx")).worksheets[0]
    headers = [c.value for c in sheet[1]]
    assert all(row[headers.index("Rocche")] in (None, "") and row[headers.index("KG")] in (None, "")
               for row in sheet.iter_rows(min_row=2, values_only=True))

    (tmp_path / "e" / "filato").mkdir(parents=True)
    request = ConversionRequest(kind="elvy", data_path=FIXTURES / "data_biglietti_elvy.xlsx", dispo_path=None,
                                template=_template(tmp_path / "e" / "T.docx"), output_dir=tmp_path / "e",
                                filato_dir=tmp_path / "e" / "filato", data_biglietti_only=True)
    result = convert_customer(request, CommonSources())
    assert result.filato_file.name == "Filato X Tinturia.xlsx"
    filato = list(openpyxl.load_workbook(result.filato_file).worksheets[0].iter_rows(min_row=2, values_only=True))
    assert [(r[2], r[3]) for r in filato] == [(159905, 768), (159398, 384)]            # the raw batches of ELVY's rows and their cones
    assert sum(1 for f in result.files if f.suffix == ".docx") == 2                     # one Word file for the PG-X rows


def test_a_patch_reference_stays_in_the_commento_in_order_and_is_never_a_raw_batch(tmp_path):
    """'PG-159905-PO-1529-2026-patch 159121': the raw batch is what follows PG-, everything from the PO on is the Commento
    (the patch number is the customer's colour reference, not a yarn batch)."""
    (tmp_path / "filato").mkdir()
    request = ConversionRequest(kind="elvy", data_path=FIXTURES / "data_biglietti_elvy.xlsx", dispo_path=None,
                                template=_template(tmp_path / "T.docx"), output_dir=tmp_path, filato_dir=tmp_path / "filato",
                                data_biglietti_only=True)
    result = convert_customer(request, CommonSources())
    sheet = openpyxl.load_workbook(next(f for f in result.files if f.suffix == ".xlsx")).worksheets[0]
    headers = [c.value for c in sheet[1]]
    rows = list(sheet.iter_rows(min_row=2, values_only=True))
    assert [(r[headers.index("Commento")], r[headers.index("Partita GG")]) for r in rows] == [
        ("PO-1529-2026-patch 159121", "159905"), ("PO-1529-2026-patch 156722", "159905"),
        ("PO-1529-2026-patch 159123", "159398"), ("PO-1529-2026-patch 152975", None), ("PO-1529-2026", None)]
    from docx import Document
    headers_word = [t.rows[0].cells[1].text for f in result.files if f.suffix == ".docx" for t in Document(f).tables]
    assert "ELVY-PO-1529-2026-patch 159121" in headers_word and "ELVY-PO-1529-2026-patch 152975" in headers_word
