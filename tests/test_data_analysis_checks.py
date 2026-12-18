"""Data Analysis checks: each one finds the problem planted in a small workbook, and stays quiet on clean data."""
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from calculate.analysis import checks_cross, checks_files, checks_state, engine, readers
from calculate.analysis.findings import Finding, Severity
from calculate.analysis.inputs import ProgramState
from calculate.analysis.settings import make

NOW = datetime(2026, 12, 8, 10, 0)
SETTINGS = make(now=NOW)


def workbook(tmp_path: Path, name: str, rows: list[list], title_rows: int = 0) -> Path:
    path = tmp_path / name
    frame = pd.DataFrame(([[None] * len(rows[0])] * title_rows) + rows)
    frame.to_excel(path, header=False, index=False)
    return path


def table(tmp_path, key, rows, name=None, title_rows=0):
    return readers.read_table(key, workbook(tmp_path, name or f"{key}.xlsx", rows, title_rows))


def ids(findings: list[Finding]) -> set[str]:
    return {f.check for f in findings}


# ----------------------------------------------------------------------------- reader
PROD_HEADER = ["Machine Name", "Partia Col", "Peso", "Codice", "Cliente", "Color RGB", "Process type",
               "Start", "End", "Rilavorazione"]


def prod_row(partita, start="02.02.25   07:00:00 am", end="02.02.25   09:00:00 am", peso=100, rgb="RGB(1/2/3)",
             process_type="Nuovo [1]", cliente="MED"):
    return ["MC01", partita, peso, "L01", cliente, rgb, process_type, start, end, 0]


def test_header_is_found_by_content_not_by_position(tmp_path):
    rows = [["Batch Queue", None, None, None], ["n. bagno", "Machine", "Batch Start", "Redye"], [1, 3301, "x", 0]]
    result = table(tmp_path, "copertura", rows)
    assert result.header_row == 1 and list(result.frame.columns)[:2] == ["n. bagno", "Machine"]
    assert len(result.frame) == 1 and result.excel_row(result.frame.index[0]) == 3


def test_a_file_that_is_not_the_source_is_refused(tmp_path):
    with pytest.raises(ValueError):
        table(tmp_path, "produzione", [["a", "b"], [1, 2]])


def test_repeated_header_row_is_removed_and_reported(tmp_path):
    result = table(tmp_path, "produzione", [PROD_HEADER, PROD_HEADER, prod_row("1")])
    assert result.repeated_headers == [1] and len(result.frame) == 1
    assert ids(checks_files.check_repeated_header(result, SETTINGS)) == {"produzione.repeated_header"}


@pytest.mark.parametrize("text, expected", [("1.234,5", 1234.5), ("12,5", 12.5), ("7", 7.0), ("abc", None)])
def test_numbers_with_a_decimal_comma_are_read(text, expected):
    value = readers.to_numbers(pd.Series([text])).iloc[0]
    assert (pd.isna(value) if expected is None else value == expected)


def test_dates_are_read_from_text_and_from_excel_values():
    series = pd.Series(["02.02.25   07:41:55 am", "30/10/2204", pd.Timestamp("2026-01-05"), "not a date"])
    result = readers.to_dates(series)
    assert result.iloc[0] == pd.Timestamp("2025-02-02 07:41:55")
    assert result.iloc[1].year == 2204 and result.iloc[2] == pd.Timestamp("2026-01-05") and pd.isna(result.iloc[3])


# ----------------------------------------------------------------------------- PRODUZIONE
def test_clean_production_has_no_findings(tmp_path):
    rows = [PROD_HEADER] + [prod_row(str(i)) for i in range(1, 30)]
    result = table(tmp_path, "produzione", rows)
    found = []
    for check in checks_files.GENERIC_CHECKS + checks_files.PER_SOURCE_CHECKS["produzione"]:
        found += check(result, SETTINGS)
    assert found == []


def test_shifted_production_rows_are_found_with_their_dates(tmp_path):
    rows = [PROD_HEADER] + [prod_row(str(i)) for i in range(1, 20)]
    rows.append(prod_row("900", rgb="MED-CASEY", process_type="RGB(224/210/175)", start="01.12.26   07:00:00 am",
                         end="01.12.26   09:00:00 am"))
    rows.append(prod_row("901", rgb="MED-CASEY", process_type="RGB(1/1/1)"))
    found = checks_files.check_produzione_shifted(table(tmp_path, "produzione", rows), SETTINGS)
    assert len(found) == 1
    finding = found[0]
    assert finding.count == 2 and finding.severity is Severity.HIGH          # one of them is from the last 60 days
    assert "Partita Col 900" in finding.examples[0] and "01/12/2026" in finding.detail


def test_old_shifted_rows_are_medium(tmp_path):
    rows = [PROD_HEADER] + [prod_row(str(i)) for i in range(1, 20)] + [prod_row("9", rgb="X", process_type="RGB(1/1/1)")]
    found = checks_files.check_produzione_shifted(table(tmp_path, "produzione", rows), SETTINGS)
    assert found[0].severity is Severity.MEDIUM


def test_bad_times_and_weights_are_found(tmp_path):
    rows = [PROD_HEADER, prod_row("1"),
            prod_row("2", start="02.02.25   09:00:00 am", end="02.02.25   07:00:00 am"),           # ends before it starts
            prod_row("3", start="02.02.25   07:00:00 am", end="05.02.25   07:00:00 am"),           # 72 hours
            prod_row("4", start="garbage", end="02.02.25   07:00:00 am"),
            prod_row("5", peso=0)]
    result = table(tmp_path, "produzione", rows)
    found = ids(checks_files.check_produzione_times(result, SETTINGS)) | ids(checks_files.check_produzione_weight(result, SETTINGS))
    assert found == {"produzione.end_before_start", "produzione.run_too_long", "produzione.unreadable_times", "produzione.bad_weight"}


@pytest.mark.parametrize(
    ("header", "partite", "expected"),
    [
        ("Partita colore", ["10", "11"], "Partita Col 11: Peso = 0"),
        ("Partia Col", ["10", "10"], "row 3: Peso = 0"),
        ("Partita Colore", ["10", ""], "row 3: Peso = 0"),
        ("Partita GG", ["10", "11"], "row 3: Peso = 0"),
        ("Batch", ["10", "11"], "row 3: Peso = 0"),
    ],
)
def test_row_evidence_uses_only_unique_partita_columns(tmp_path, header, partite, expected):
    headers = PROD_HEADER.copy()
    headers[1] = header
    rows = [headers, prod_row(partite[0]), prod_row(partite[1], peso=0)]
    finding = checks_files.check_produzione_weight(table(tmp_path, "produzione", rows), SETTINGS)[0]

    assert finding.examples == (expected,)
    assert finding.items[0]["Excel row"] == 3


def test_extract_workbook_keeps_partita_col_and_excel_row(tmp_path):
    from openpyxl import load_workbook

    from calculate.analysis.extract import write_finding_workbook

    finding = checks_files.check_produzione_weight(
        table(tmp_path, "produzione", [PROD_HEADER, prod_row("10"), prod_row("11", peso=0)]), SETTINGS
    )[0]
    target = tmp_path / "finding.xlsx"
    write_finding_workbook(finding, None, target)

    sheet = load_workbook(target, data_only=True)["Items"]
    assert [cell.value for cell in sheet[1]] == ["Excel row", "Partita Col", "Detail", "Suggested fix"]
    assert [cell.value for cell in sheet[2]][:3] == [3, "11", "Peso = 0"]


def test_duplicate_rows_name_the_row_they_repeat(tmp_path):
    rows = [PROD_HEADER, prod_row("1"), prod_row("2"), prod_row("2")]
    found = checks_files.check_duplicate_rows(table(tmp_path, "produzione", rows), SETTINGS)
    assert found[0].count == 1 and found[0].examples == ("row 4 repeats row 3",)


# ----------------------------------------------------------------------------- DFM / LISTINI
DFM_HEADER = ["DISPOSIZIONEDFM", "PARTITADFM", "ARTICOLODFM", "DESCRIZIONECDMACCHINA", "DATAINS", "DATA_USCITA", "DATA_CLIENTE"]


def test_dfm_implausible_dates_are_found_but_normal_dates_are_not(tmp_path):
    rows = [DFM_HEADER, ["1", "10", "A1", "M", "05/01/2026", "20/01/2026", "30/01/2026"],
            ["2", "11", "A1", "M", "05/01/2026", "20/01/2026", "30/10/2204"]]
    found = checks_files.check_dfm_dates(table(tmp_path, "dfm", rows), SETTINGS)
    assert ids(found) == {"dfm.implausible_dates.data_cliente"}
    assert found[0].examples == ("PARTITADFM 11: Disposizione 2, DATA_CLIENTE = 30/10/2204",)
    assert found[0].items[0] == {"PARTITADFM": "11", "Detail": "Disposizione 2, DATA_CLIENTE = 30/10/2204"}


def test_dfm_warning_uses_the_row_number_when_the_partita_repeats_in_a_row_that_is_not_listed(tmp_path):
    rows = [DFM_HEADER,
            ["1", "11", "A1", "M", "05/01/2026", "20/01/2026", "30/01/2026"],      # same PARTITADFM, normal dates
            ["2", "11", "A1", "M", "05/01/2026", "20/01/2026", "30/10/2204"]]      # the only row that is warned about
    found = checks_files.check_dfm_dates(table(tmp_path, "dfm", rows), SETTINGS)
    assert found[0].examples == ("row 3: Disposizione 2, DATA_CLIENTE = 30/10/2204",)
    assert "PARTITADFM" not in found[0].items[0] and found[0].items[0]["Excel row"] == 3


def test_dfm_warning_uses_row_numbers_when_warned_partita_ids_repeat(tmp_path):
    rows = [DFM_HEADER,
            ["2", "11", "A1", "M", "05/01/2026", "20/01/2026", "30/10/2204"],
            ["3", "11", "A1", "M", "05/01/2026", "20/01/2026", "30/10/2204"]]
    finding = checks_files.check_dfm_dates(table(tmp_path, "dfm", rows), SETTINGS)[0]

    assert finding.examples == (
        "row 2: Disposizione 2, DATA_CLIENTE = 30/10/2204",
        "row 3: Disposizione 3, DATA_CLIENTE = 30/10/2204",
    )
    assert all("Excel row" in item for item in finding.items)


def test_dfm_extract_uses_partitadfm_without_an_excel_row_column(tmp_path):
    from openpyxl import load_workbook

    from calculate.analysis.extract import write_finding_workbook

    rows = [DFM_HEADER, ["2", "11", "A1", "M", "05/01/2026", "20/01/2026", "30/10/2204"]]
    finding = checks_files.check_dfm_dates(table(tmp_path, "dfm", rows), SETTINGS)[0]
    target = tmp_path / "dfm_finding.xlsx"
    write_finding_workbook(finding, None, target)

    book = load_workbook(target, data_only=True)
    items = book["Items"]
    assert [cell.value for cell in items[1]] == ["PARTITADFM", "Detail", "Suggested fix"]
    assert [cell.value for cell in items[2]][:2] == ["11", "Disposizione 2, DATA_CLIENTE = 30/10/2204"]
    assert "Excel row" not in [row[0].value for row in book["Problem"].iter_rows()]


LISTINI_HEADER = ["LISTINOLPZ", "ARTICOLOLPZ", "CLARTICOLO", "LIVELLOLPZ", "CLCOLORE", "DATAINIZIOVAL", "DATAFINEVAL", "PREZZOLPZ"]


def test_listini_conflict_needs_the_same_item_level_colour_and_period(tmp_path):
    rows = [LISTINI_HEADER,
            ["9001", "A1", "", "00", "", "01/04/2026", "", 3.0],
            ["9001", "A1", "", "00", "", "01/04/2026", "", 3.5],          # same everything, other price: conflict
            ["9001", "A1", "", "01", "", "01/04/2026", "", 4.0],          # other level: fine
            ["9001", "A1", "", "00", "", "01/10/2026", "", 4.5],          # other period: fine
            ["9003", "", "CL1", "00", "", "01/04/2026", "", 1.0],         # two article classes, two prices: fine
            ["9003", "", "CL2", "00", "", "01/04/2026", "", 2.0],
            ["9002", "", "", "00", "", "01/04/2026", "", 2.0],            # no item at all: reported separately
            ["9002", "", "", "00", "", "01/04/2026", "", 2.5]]
    found = checks_files.check_listini_prices(table(tmp_path, "listini", rows), SETTINGS)
    by_id = {f.check: f for f in found}
    assert by_id["listini.conflicting_prices"].count == 1 and by_id["listini.conflicting_prices"].severity is Severity.HIGH
    assert by_id["listini.conflicting_prices"].examples[0].endswith("prices 3, 3.5")   # not the other level or period
    assert by_id["listini.no_item"].count == 2
    assert "listini.bad_price" not in by_id


# ----------------------------------------------------------------------------- WINCOINT
WIN_HEADER = ["Cliente", "Articolo", "Data", "Consegna", "Partita", "Prezzo", "Rimanenza"]


def test_wincoint_ignores_the_total_row_and_the_repeated_header(tmp_path):
    d = pd.Timestamp
    rows = [WIN_HEADER, WIN_HEADER,
            ["3004", "A", d("2026-07-28"), d("2026-08-27"), "157953", "USD 1", 6],
            ["3200", "A", d("2026-09-29"), d("2026-09-25"), "159260", "USD 1", 5],      # delivery before the order
            ["3200", "A", d("2026-09-29"), None, "159261", "", 5],                       # no delivery date, no price
            [None, None, None, None, None, None, 31370]]                                 # total row
    found = {f.check: f for f in checks_files.check_wincoint_rows(table(tmp_path, "wincoint", rows), SETTINGS)}
    assert set(found) == {"wincoint.delivery_before_order", "wincoint.no_delivery_date", "wincoint.no_price"}
    assert all(f.count == 1 for f in found.values())


# ----------------------------------------------------------------------------- COPERTURA
def test_copertura_queue_age_is_read_from_the_print_stamp(tmp_path, monkeypatch):
    rows = [["Batch Queue (short)", None, None, None], ["07.10.26  09:57:09 am", None, None, None],
            ["n. bagno", "Machine", "Batch Start", "Redye"], [1, 3301, "x", 0]]
    result = table(tmp_path, "copertura", rows)
    found = checks_files.check_copertura_queue(result, SETTINGS)
    assert ids(found) == {"copertura.stale_queue"} and "62 days" in found[0].title
    assert checks_files.check_copertura_queue(result, make(now=datetime(2026, 10, 7, 12, 0))) == []


def test_copertura_unknown_machines_use_the_master_data_table(tmp_path, monkeypatch):
    monkeypatch.setattr("calculate.constants.MACHINE_NUMBER_BY_CODE", {3301: 11})
    rows = [["n. bagno", "Machine", "Batch Start", "Redye"], [1, 3301, "x", 0], [2, 3305, "x", 0], [3, 3305, "x", 0]]
    found = checks_files.check_copertura_machines(table(tmp_path, "copertura", rows), SETTINGS)
    assert found[0].count == 2 and found[0].examples == ("machine code 3305",)
    monkeypatch.setattr("calculate.constants.MACHINE_NUMBER_BY_CODE", {})
    assert checks_files.check_copertura_machines(table(tmp_path, "copertura", rows), SETTINGS) == []


# ----------------------------------------------------------------------------- between files
def test_cross_file_checks_report_only_what_is_missing(tmp_path):
    prod = table(tmp_path, "produzione", [PROD_HEADER, prod_row("1"), prod_row("2"), prod_row("3")])
    dfm = table(tmp_path, "dfm", [DFM_HEADER, ["1", "1", "A1", "M", "05/01/2026", "", ""], ["2", "2", "A9", "M", "05/01/2026", "", ""]])
    art = table(tmp_path, "articoli", [["Articolo Filato", "Marca", "TITOLO"], ["A1", "X", "30/1"]])
    tables = {"produzione": prod, "dfm": dfm, "articoli": art}
    found = {f.check: f for f in
             checks_cross.check_produzione_vs_dfm(tables, SETTINGS) + checks_cross.check_dfm_articles_vs_articoli(tables, SETTINGS)}
    assert found["cross.produzione_not_in_dfm"].examples == ("Partita 3",)
    assert found["cross.dfm_articles_not_in_articoli"].examples == ("Articolo A9",)
    tables["dfm"] = table(tmp_path, "dfm", [DFM_HEADER, ["1", "3", "A1", "M", "05/01/2026", "", ""],
                                             ["2", "1", "A1", "M", "05/01/2026", "", ""], ["3", "2", "A1", "M", "05/01/2026", "", ""]])
    assert checks_cross.check_produzione_vs_dfm(tables, SETTINGS) == []
    assert checks_cross.check_uscita_vs_dfm(tables, SETTINGS) == []         # no Uscita file: nothing to compare


# ----------------------------------------------------------------------------- program state
def state(**kw) -> ProgramState:
    base = dict(paths={}, ready={k: True for k in ("produzione", "dfm", "uscita", "wincoint")})
    base.update(kw)
    return ProgramState(**base)


def test_source_not_loaded_names_the_pages_that_need_it():
    found = checks_state.check_sources_loaded(state(ready={"magazino": False, "dfm": True}), SETTINGS)
    assert [f.check for f in found] == ["state.not_loaded.magazino"] and "magazino" in found[0].detail


def test_a_file_saved_after_the_upload_is_flagged_only_beyond_the_slack(tmp_path):
    path = tmp_path / "DFM.xlsx"
    path.write_text("x")
    modified = datetime.fromtimestamp(path.stat().st_mtime)
    newer = state(paths={"dfm": str(path)}, uploads={"dfm": {"uploaded_at": (modified - timedelta(hours=3)).isoformat()}})
    same = state(paths={"dfm": str(path)}, uploads={"dfm": {"uploaded_at": (modified - timedelta(seconds=30)).isoformat()}})
    assert ids(checks_state.check_files_newer_than_load(newer, SETTINGS)) == {"state.file_newer.dfm"}
    assert checks_state.check_files_newer_than_load(same, SETTINGS) == []


def test_stale_and_failed_uploads():
    uploads = {"produzione": {"uploaded_at": (NOW - timedelta(days=9)).isoformat(), "status": "ok", "file_name": "P.xlsx"},
               "dfm": {"uploaded_at": (NOW - timedelta(hours=5)).isoformat(), "status": "ok"},
               "uscita": {"uploaded_at": (NOW - timedelta(hours=5)).isoformat(), "status": "error", "message": "bad sheet"},
               "listini": {"uploaded_at": (NOW - timedelta(days=90)).isoformat(), "status": "ok"}}   # not a daily source
    found = {f.check: f for f in checks_state.check_upload_age_and_status(state(uploads=uploads), SETTINGS)}
    assert set(found) == {"state.stale.produzione", "state.upload_failed.uscita"}
    assert found["state.stale.produzione"].severity is Severity.MEDIUM and found["state.upload_failed.uscita"].severity is Severity.HIGH


def test_situazione_behind_uscita():
    states = pd.DataFrame({"partita": ["1", "2", "3"], "data_uscita": ["", "2026-12-01", ""]})
    uscita = pd.DataFrame({"partita": ["1", "2", "9"]})
    found = checks_state.check_situazione_behind_uscita(state(states=states, uscita=uscita), SETTINGS)
    assert found[0].count == 1 and found[0].examples == ("Partita 1",)
    assert checks_state.check_situazione_behind_uscita(state(states=states), SETTINGS) == []


def test_notifications_of_one_family_are_grouped_and_resolved_ones_are_left_out():
    items = [{"key": f"k{i}", "title": f"Price missing for order {i}", "category": "Prezzi", "page": "Prezzi", "status": "open",
              "message": f"m{i}", "severity": "medium", "created_at": NOW.isoformat()} for i in range(12)]
    items += [{"key": "r", "title": "Price missing for order 99", "category": "Prezzi", "status": "resolved"}]
    items += [{"key": "old", "title": "Old", "category": "Other", "status": "open", "severity": "high",
               "created_at": (NOW - timedelta(days=45)).isoformat()}]
    found = checks_state.check_notification_families(state(notifications=items), SETTINGS)
    by = {f.check.split(".")[1]: f for f in found}
    assert by["recurring"].count == 12 and by["old_high"].count == 1


# ----------------------------------------------------------------------------- the run
def test_a_broken_check_is_recorded_and_the_rest_still_runs(tmp_path, monkeypatch):
    path = workbook(tmp_path, "PRODUZIONE.xlsx", [PROD_HEADER, prod_row("1"), prod_row("1")])
    st = state(paths={"produzione": str(path)})

    def broken(_table, _settings):
        raise RuntimeError("boom")

    monkeypatch.setitem(checks_files.PER_SOURCE_CHECKS, "produzione", (broken,) + checks_files.PER_SOURCE_CHECKS["produzione"])
    monkeypatch.setattr(engine, "PER_SOURCE_CHECKS", checks_files.PER_SOURCE_CHECKS)
    report = engine.run_analysis(st, SETTINGS)
    assert [name for name, _ in report.failures] == ["produzione.broken"]
    assert "produzione.duplicate_rows" in {f.check for f in report.findings}
    assert any(f.check == "analysis.check_failed.produzione.broken" for f in report.findings)


def test_an_unreadable_file_becomes_a_finding_not_a_clean_bill(tmp_path):
    bad = tmp_path / "DFM.xlsx"
    bad.write_text("this is not a workbook")
    report = engine.run_analysis(state(paths={"dfm": str(bad)}), SETTINGS)
    assert "dfm" in report.unreadable
    assert any(f.check == "analysis.unreadable.dfm" and f.severity is Severity.MEDIUM for f in report.findings)


def test_the_run_reports_progress_and_sorts_findings_by_severity(tmp_path):
    path = workbook(tmp_path, "PRODUZIONE.xlsx", [PROD_HEADER, prod_row("1"), prod_row("1", peso=0)])
    seen = []
    report = engine.run_analysis(state(paths={"produzione": str(path)}), SETTINGS, progress=lambda m, f: seen.append(f))
    assert seen[0] < seen[-1] == 1.0
    severities = [int(f.severity) for f in report.sorted_findings()]
    assert severities == sorted(severities, reverse=True)
    frame = report.to_frame()
    assert list(frame.columns)[:2] == ["Severity", "Area"] and len(frame) == len(report.findings)


def test_the_analysis_never_changes_the_files_it_reads(tmp_path):
    path = workbook(tmp_path, "PRODUZIONE.xlsx", [PROD_HEADER, prod_row("1")])
    before = (path.stat().st_mtime_ns, path.read_bytes())
    engine.run_analysis(state(paths={"produzione": str(path)}), SETTINGS)
    assert (path.stat().st_mtime_ns, path.read_bytes()) == before


def test_a_single_problem_reads_as_singular(tmp_path):
    d = pd.Timestamp
    rows = [WIN_HEADER, ["3200", "A", d("2026-09-29"), d("2026-09-25"), "159260", "USD 1", 5]]
    found = checks_files.check_wincoint_rows(table(tmp_path, "wincoint", rows), SETTINGS)
    assert found[0].title == "WINCOINT: 1 order with a delivery date before the order date"
    rows = [PROD_HEADER] + [prod_row(str(i)) for i in range(1, 20)] + [prod_row("9", rgb="X", process_type="RGB(1/1/1)")]
    assert "1 row with shifted cells" in checks_files.check_produzione_shifted(table(tmp_path, "produzione", rows), SETTINGS)[0].title


def test_source_files_that_left_the_disk_are_one_finding_and_only_for_loaded_sources(tmp_path):
    present = tmp_path / "DFM.xlsx"
    present.write_text("x")
    st = state(paths={"dfm": str(present), "uscita": str(tmp_path / "gone.xlsx"), "produzione": str(tmp_path / "gone2.xlsx"),
                      "qualita": str(tmp_path / "never_loaded.xlsx"), "wincoint": ""},
               ready={"dfm": True, "uscita": True, "produzione": True, "qualita": False, "wincoint": True})
    found = checks_state.check_files_on_disk(st, SETTINGS)
    assert len(found) == 1 and found[0].count == 2 and "2 source files no longer on disk: uscita, produzione" == found[0].title
    assert checks_state.check_files_on_disk(state(paths={"uscita": str(tmp_path / "gone.xlsx")}, ready={"uscita": True}), SETTINGS)[0].title.startswith("1 source file no longer")
    assert checks_state.check_files_on_disk(state(paths={"dfm": str(present)}, ready={"dfm": True}), SETTINGS) == []


def test_the_missing_file_message_explains_the_moved_computer_case(tmp_path):
    found = checks_state.check_files_on_disk(state(paths={"uscita": str(tmp_path / "C-Users-someone-gone.xlsx")}, ready={"uscita": True}), SETTINGS)[0]
    assert "another computer" in found.detail and "Upload the current files again on this computer" in found.action
