"""Machine 4 is code 3305 (not 3300), in the defaults and everywhere the defaults reach; Data Analysis catches a table that disagrees."""
import pandas as pd
import pytest

from calculate import constants
from calculate.analysis import checks_cross, readers
from calculate.analysis.settings import make
from datetime import datetime
from utility import master_data

SETTINGS = make(now=datetime(2026, 12, 10, 21, 0))


def test_the_default_machine_table_has_machine_4_on_code_3305():
    rows = {number: (code, capacity) for code, number, capacity in constants._DEFAULT_MACHINE_ROWS}
    assert rows["4"] == ("3305", "672")
    assert "3300" not in {code for code, _n, _c in constants._DEFAULT_MACHINE_ROWS}


def test_the_default_master_data_has_machine_4_on_code_3305():
    machines = {m["number"]: m["code"] for m in master_data.DEFAULTS["machines"]}
    assert machines["4"] == "3305" and "3300" not in machines.values()


def test_a_missing_machine_4_is_added_with_code_3305(monkeypatch):
    monkeypatch.setattr("utility.master_data.load", lambda: {"machines": [{"code": "3301", "number": "11", "rocche": "6"}]})
    rows = constants._load_machine_rows()
    assert ("3305", "4", 672) in rows


def test_the_program_reads_code_3305_as_machine_4_and_3300_as_nothing():
    constants.reload_machines()
    assert constants.MACHINE_NUMBER_BY_CODE[3305] == 4 and 3300 not in constants.MACHINE_NUMBER_BY_CODE


# ----------------------------------------------------------------------------- Data Analysis: Master Data vs PRODUZIONE
HEADER = ["Machine", "Machine Name", "Partia Col", "Peso", "Codice", "Cliente", "Color RGB", "Process type", "Start", "End", "Rilavorazione"]


def production(tmp_path, pairs):
    rows = [HEADER] + [[code, name, str(i), 100, "L01", "MED", "RGB(1/2/3)", "Nuovo [1]", "02.02.25   07:00:00 am",
                        "02.02.25   09:00:00 am", 0] for i, (code, name) in enumerate(pairs)]
    path = tmp_path / "PRODUZIONE.xlsx"
    pd.DataFrame(rows).to_excel(path, header=False, index=False)
    return {"produzione": readers.read_table("produzione", path)}


def test_a_machine_whose_code_master_data_has_wrong_is_reported_with_the_fix(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "MACHINE_NUMBER_BY_CODE", {3300: 4, 3301: 11})          # an old saved table: machine 4 on 3300
    tables = production(tmp_path, [("3305", "MC04")] * 5 + [("3301", "MC11")] * 3)
    found = checks_cross.check_master_data_machines(tables, SETTINGS)
    assert len(found) == 1 and found[0].count == 1 and found[0].page == "Master Data"
    item = found[0].items[0]
    assert item["Machine (PRODUZIONE)"] == "MC04" and item["Code in PRODUZIONE"] == 3305 and item["Runs"] == 5
    assert item["Master Data says"] == "no machine has this code" and "machine 4 under code 3300" in item["Master Data for this machine"]
    assert item["Suggested fix"] == "In Master Data > Machines set machine 4's code to 3305"


def test_a_code_that_means_another_machine_in_master_data_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "MACHINE_NUMBER_BY_CODE", {3305: 9})
    found = checks_cross.check_master_data_machines(production(tmp_path, [("3305", "MC04")] * 3), SETTINGS)
    assert found[0].items[0]["Master Data says"] == "code 3305 is machine 9"


def test_a_table_that_agrees_with_production_raises_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "MACHINE_NUMBER_BY_CODE", {3305: 4, 3301: 11})
    assert checks_cross.check_master_data_machines(production(tmp_path, [("3305", "MC04"), ("3301", "MC11")]), SETTINGS) == []


def test_an_empty_master_data_table_or_no_production_file_is_not_judged(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "MACHINE_NUMBER_BY_CODE", {})
    assert checks_cross.check_master_data_machines(production(tmp_path, [("3305", "MC04")]), SETTINGS) == []
    monkeypatch.setattr(constants, "MACHINE_NUMBER_BY_CODE", {3305: 4})
    assert checks_cross.check_master_data_machines({}, SETTINGS) == []


def test_a_row_with_the_wrong_machine_name_does_not_make_the_code_wrong(tmp_path, monkeypatch):
    monkeypatch.setattr(constants, "MACHINE_NUMBER_BY_CODE", {3303: 8})
    tables = production(tmp_path, [("3303", "MC08")] * 9 + [("3303", "MC07")])              # the usual name of 3303 wins
    assert checks_cross.check_master_data_machines(tables, SETTINGS) == []
