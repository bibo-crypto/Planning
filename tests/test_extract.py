"""'Extract this problem to Excel': every affected row of a finding, each with a suggested fix."""
import re
from datetime import datetime

import numpy as np
import openpyxl
import pandas as pd
import pytest

from calculate.analysis import checks_cross, checks_files, readers
from calculate.analysis.extract import FIX_COLUMN, item_columns, safe_file_name, write_finding_workbook
from calculate.analysis.findings import AnalysisReport, Examples, Finding, Severity
from calculate.analysis.settings import make

SETTINGS = make(now=datetime(2026, 12, 10, 21, 0))


def finding(items=(), examples=(), **kw):
    base = dict(check="x.check", area="Source files", severity=Severity.MEDIUM, title="LISTINI.xlsx: 12 duplicate rows",
                detail="why", action="the general fix", source="listini", count=len(items))
    base.update(kw)
    return Finding(examples=examples, items=tuple(items), **base)


def read(path):
    book = openpyxl.load_workbook(path)
    return book, [list(r) for r in book["Items"].iter_rows(values_only=True)]


# ----------------------------------------------------------------------------- the workbook
def test_every_item_is_written_with_its_own_fix_or_the_general_one(tmp_path):
    items = [{"Excel row": 5, "Detail": "a", FIX_COLUMN: "Delete row 5"}, {"Excel row": 9, "Detail": "b"}]
    rows_written = write_finding_workbook(finding(items), None, tmp_path / "out.xlsx")
    _book, rows = read(tmp_path / "out.xlsx")
    assert rows_written == 2 and rows[0] == ["Excel row", "Detail", FIX_COLUMN]
    assert rows[1] == [5, "a", "Delete row 5"] and rows[2] == [9, "b", "the general fix"]


def test_all_items_are_written_not_only_the_first_five(tmp_path):
    items = [{"Excel row": i, "Detail": f"row {i}"} for i in range(2, 3002)]
    write_finding_workbook(finding(items), None, tmp_path / "big.xlsx")
    _book, rows = read(tmp_path / "big.xlsx")
    assert len(rows) == 3001 and rows[-1][0] == 3001


def test_columns_follow_the_order_the_items_introduce_them():
    f = finding([{"Partita": "1", "Column": "tinto"}, {"Partita": "2", "Column": "cq", "Extra": "x", FIX_COLUMN: "f"}])
    assert item_columns(f) == ["Partita", "Column", "Extra"]


def test_the_problem_sheet_says_what_where_and_what_to_do(tmp_path):
    report = AnalysisReport(source_files={"listini": "C:/data/LISTINI.xlsx"})
    write_finding_workbook(finding([{"Excel row": 3}], count=12), report, tmp_path / "p.xlsx")
    sheet = openpyxl.load_workbook(tmp_path / "p.xlsx")["Problem"]
    values = {row[0]: row[1] for row in sheet.iter_rows(values_only=True)}
    assert values["Finding"] == "LISTINI.xlsx: 12 duplicate rows" and values["Severity"] == "Medium"
    assert values["Source file"] == "C:/data/LISTINI.xlsx" and values["Affected rows / items"] == 12
    assert values["What it means"] == "why" and values["What to do"] == "the general fix"


def test_a_finding_without_rows_still_gives_one_row_to_read(tmp_path):
    write_finding_workbook(finding(), None, tmp_path / "none.xlsx")
    _book, rows = read(tmp_path / "none.xlsx")
    assert rows == [["Detail", FIX_COLUMN], ["LISTINI.xlsx: 12 duplicate rows", "the general fix"]]


def test_examples_without_items_become_one_item_each():
    f = Finding(check="c", area="a", severity=Severity.LOW, title="t", detail="d", action="act", examples=("one", "two"))
    assert [i["Detail"] for i in f.items] == ["one", "two"]


def test_examples_of_carries_every_item_and_still_compares_as_a_short_tuple():
    shown = Examples.of([f"l{i}" for i in range(9)], [{"n": i} for i in range(9)], limit=3)
    assert shown == ("l0", "l1", "l2") and len(shown.all_items) == 9
    f = Finding(check="c", area="a", severity=Severity.LOW, title="t", detail="d", action="act", examples=shown)
    assert len(f.items) == 9 and f.examples == ("l0", "l1", "l2")


def test_text_that_starts_like_a_formula_stays_text_and_nan_is_empty(tmp_path):
    items = [{"Detail": "=SUM(A1:A9)", "Number": np.int64(7), "Missing": float("nan"), "Neg": "-0:41:37"}]
    write_finding_workbook(finding(items), None, tmp_path / "t.xlsx")
    sheet = openpyxl.load_workbook(tmp_path / "t.xlsx")["Items"]
    assert sheet["A2"].value == "=SUM(A1:A9)" and sheet["A2"].data_type == "s"
    assert sheet["B2"].value == 7 and sheet["C2"].value in ("", None) and sheet["D2"].value == "-0:41:37"


def test_the_file_name_is_safe_on_any_computer():
    name = safe_file_name(finding(check="notifications.recurring.Prices.Category needs review / ()"), datetime(2026, 12, 10, 21, 5))
    assert re.fullmatch(r"[a-z0-9_]+_20261210_2105\.xlsx", name)


# ----------------------------------------------------------------------------- the checks hand over every row
def workbook_table(tmp_path, key, rows, name):
    path = tmp_path / name
    pd.DataFrame(rows).to_excel(path, header=False, index=False)
    return readers.read_table(key, path)


PROD_HEADER = ["Machine Name", "Partia Col", "Peso", "Codice", "Cliente", "Color RGB", "Process type", "Start", "End", "Rilavorazione"]


def prod_row(n):
    return ["MC01", str(n), 100, "L01", "MED", "RGB(1/2/3)", "Nuovo [1]", "02.02.25   07:00:00 am", "02.02.25   09:00:00 am", 0]


def test_twelve_duplicate_rows_are_twelve_items_with_the_row_to_delete(tmp_path):
    rows = [PROD_HEADER, prod_row(1)] + [prod_row(1)] * 12 + [prod_row(2)]
    found = checks_files.check_duplicate_rows(workbook_table(tmp_path, "produzione", rows, "P.xlsx"), SETTINGS)[0]
    assert found.count == 12 and len(found.examples) == 5 and len(found.items) == 12
    assert found.items[0] == {"Excel row": 3, "Repeats row": 2, FIX_COLUMN: "Delete row 3: it repeats row 2"}


def test_listini_duplicate_rows_show_article_code_level_and_price(tmp_path):
    header = ["LISTINOLPZ", "ARTICOLOLPZ", "CLARTICOLO", "LIVELLOLPZ", "CLCOLORE",
              "DATAINIZIOVAL", "DATAFINEVAL", "PREZZOLPZ"]
    rows = [
        header,
        ["9001", "A1", "A1", "00", "007", "01/04/2026", "", 3.0],
        ["9001", "A1", "A1", "00", "007", "02/04/2026", "", 3.0],
        ["9001", "A1", "A1", "00", "007", "01/04/2026", "", 3.5],
    ]
    found = checks_files.check_duplicate_rows(workbook_table(tmp_path, "listini", rows, "L.xlsx"), SETTINGS)[0]
    assert found.count == 1
    assert found.items[0]["Code"] == "007"
    assert found.items[0]["Articolo"] == "A1"
    assert found.items[0]["Lvl"] == "00"
    assert found.items[0]["Prezzo"] == "3"      # pandas reads a whole number from Excel as an int
    assert (found.items[0]["Excel row"], found.items[0]["Repeats row"]) == (3, 2)


def test_every_price_conflict_is_an_item_with_its_excel_rows(tmp_path):
    header = ["LISTINOLPZ", "ARTICOLOLPZ", "CLARTICOLO", "LIVELLOLPZ", "CLCOLORE", "DATAINIZIOVAL", "DATAFINEVAL", "PREZZOLPZ"]
    rows = [header]
    for n in range(7):
        rows += [["9001", f"A{n}", "", "00", "", "01/04/2026", "", 3.0], ["9001", f"A{n}", "", "00", "", "01/04/2026", "", 3.5]]
    found = checks_files.check_listini_prices(workbook_table(tmp_path, "listini", rows, "L.xlsx"), SETTINGS)
    conflicts = next(f for f in found if f.check == "listini.conflicting_prices")
    assert conflicts.count == 7 and len(conflicts.items) == 7 and len(conflicts.examples) == 5
    assert conflicts.items[0]["Excel rows"] == "2, 3" and conflicts.items[0]["Prices in the file"] == "3, 3.5"


def test_every_missing_partita_is_an_item_with_the_rows_to_look_at(tmp_path):
    prod = workbook_table(tmp_path, "produzione", [PROD_HEADER] + [prod_row(n) for n in range(1, 9)], "P.xlsx")
    dfm_header = ["DISPOSIZIONEDFM", "PARTITADFM", "ARTICOLODFM", "DESCRIZIONECDMACCHINA", "DATAINS", "DATA_USCITA", "DATA_CLIENTE"]
    dfm = workbook_table(tmp_path, "dfm", [dfm_header, ["1", "999", "A", "M", "05/01/2026", "", ""]], "D.xlsx")
    found = checks_cross.check_produzione_vs_dfm({"produzione": prod, "dfm": dfm}, SETTINGS)[0]
    assert found.count == 8 and len(found.items) == 8 and len(found.examples) == 5
    assert found.items[2] == {"Partita": "3", "Excel rows": "4", FIX_COLUMN: found.items[2][FIX_COLUMN]}
    assert "DFM" in found.items[0][FIX_COLUMN]


def test_the_generic_row_evidence_hands_over_every_row_and_shows_five(tmp_path):
    # PRODUZIONE rows with no weight: the evidence is built by the shared row helper, not by a special case
    rows = [PROD_HEADER] + [prod_row(1)] + [["MC01", str(n), 0, "L01", "MED", "RGB(1/2/3)", "Nuovo [1]", "02.02.25   07:00:00 am",
                                           "02.02.25   09:00:00 am", 0] for n in range(2, 14)]
    found = checks_files.check_produzione_weight(workbook_table(tmp_path, "produzione", rows, "P.xlsx"), SETTINGS)[0]
    assert found.count == 12 and len(found.examples) == 5 and len(found.items) == 12
    assert [i["Excel row"] for i in found.items] == list(range(3, 15))
    assert found.items[0]["Detail"] == "Peso = 0"


def test_the_shifted_row_evidence_lists_every_shifted_row(tmp_path):
    rows = [PROD_HEADER] + [prod_row(n) for n in range(1, 20)]
    shifted = [prod_row(100 + n) for n in range(8)]
    for row in shifted:
        row[5], row[6] = "MED-CASEY", "RGB(1/1/1)"                    # the colour sits under 'Process type'
    found = checks_files.check_produzione_shifted(workbook_table(tmp_path, "produzione", rows + shifted, "P2.xlsx"), SETTINGS)[0]
    assert found.count == 8 and len(found.items) == 8 and found.items[-1]["Excel row"] == 28
