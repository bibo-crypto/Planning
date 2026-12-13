"""The corrected PRODUZIONE copy: only the cells of out-of-place rows change, everything else is byte-for-byte the same."""
import datetime as dt
import importlib.util
import zipfile
from pathlib import Path

import openpyxl
import pytest
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, PatternFill

from calculate.analysis import layout_repair as lr
from calculate.analysis.produzione_fix import fix_workbook

HEADER = ["Machine", "Machine Name", "Ordine", "Bagno", "Partia Col", "Rilavorazione", "Peso", "Bagno Pieno", "Bagno ridotto",
          "Consume acqua", "Codice", "Titolo", "Cliente", "Des.Colore", "Color RGB", "Process", "Process type", "Start", "End",
          "Theoric Time", "Actual time", "Time Diff.", "Adds #", "Alarms #", "Manual Op.s #", "Step Change #", None, None, None]
P = {name: index for index, name in enumerate(HEADER) if name}
START, END = "21.04.25   11:27:26 pm", "22.04.25   09:25:08 am"
THEO, ACTUAL, DIFF = dt.time(8, 42), dt.time(9, 57, 42), dt.time(1, 15, 42)
FRONT = ["3303", "MC08", "D-1", "S1", "P%d", 0, 224.6666666666667, None, None, 1000]
DATE_FORMAT = r"dd\-mm\-yyyy"


def front(n):
    row = list(FRONT)
    row[4] = row[4] % n
    return row


def normal(n, date=None):
    return front(n) + ["C1", "100/2", "MED", "BEIGE", "RGB(1/2/3)", "Tintura [1]", "Nuovo [1]", START, END, THEO, ACTUAL, DIFF, 0, 17, 6, 2, date, None, None]


def left_shifted(n):
    return front(n) + ["C1", "100/2", "MED", "BEIGE", "RGB(1/2/3)", "Tintura [1]", "Nuovo [1]", START, END, THEO, None, ACTUAL, DIFF, 0, 17, 6, 2, None, None]


def extra_cells(n):
    return front(n) + [1000, 6650, "C1", "100/2", "MED", "BEIGE", "RGB(1/2/3)", START, END, START, None, END, THEO, ACTUAL, DIFF, 0, 17, 6, 2]


def empty_actual(n):                                 # May-Aug 2025 kind: nothing shifted, Actual time simply empty
    row = normal(n)
    row[P["Actual time"]] = None
    row[P["Time Diff."]] = "-0:41:37"
    return row


def tampered(n):                                     # looks shifted, but Time Diff. does not match: must be left alone
    row = left_shifted(n)
    row[P["Actual time"] + 2] = dt.time(3, 0)
    return row


ROWS = {
    2: normal(1, date=dt.datetime(2025, 4, 24)),     # has a date that is not the End day: must be kept
    3: normal(2),
    4: left_shifted(3),
    5: extra_cells(4),
    6: normal(5, date=10865),                        # a number in the date cell
    7: empty_actual(6),
    8: tampered(7),
}


def build(path: Path, rows: dict | None = None) -> Path:
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Sheet1"
    ws.append(HEADER)
    rows = ROWS if rows is None else rows
    for number in sorted(rows):
        ws.append(rows[number])
    for r in range(2, ws.max_row + 1):
        for column in (P["Theoric Time"] + 1, P["Actual time"] + 1):
            if isinstance(ws.cell(r, column).value, dt.time):
                ws.cell(r, column).number_format = "h:mm:ss"
        date_cell = ws.cell(r, P["Step Change #"] + 2)
        if isinstance(date_cell.value, dt.datetime):
            date_cell.number_format = DATE_FORMAT
            date_cell.alignment = Alignment(horizontal="center")
    ws.conditional_formatting.add("G2:G20", CellIsRule(operator="greaterThan", formula=["100"], fill=PatternFill("solid", bgColor="FFC7CE")))
    book.save(path)
    # openpyxl writes numbers with 16 digits: put the 17-digit value a report really holds back, to test exactness
    with zipfile.ZipFile(path) as source:
        parts = {i.filename: source.read(i.filename) for i in source.infolist()}
    sheet = "xl/worksheets/sheet1.xml"
    assert b"<v>224.6666666666667</v>" in parts[sheet]
    parts[sheet] = parts[sheet].replace(b"<v>224.6666666666667</v>", b"<v>224.66666666666666</v>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as target:
        for name, data in parts.items():
            target.writestr(name, data)
    return path


@pytest.fixture()
def fixed(tmp_path):
    source = build(tmp_path / "PRODUZIONE.xlsx")
    report = fix_workbook(source)
    return source, report, openpyxl.load_workbook(report.output).worksheets[0]


def test_the_report_counts_what_it_did(fixed):
    _source, report, _ws = fixed
    assert dict(report.kinds) == {lr.OK: 4, lr.LEFT_SHIFT: 1, lr.EXTRA_CELLS: 1, lr.UNREPAIRABLE: 1}
    assert dict(report.dates) == {"kept": 1, "filled": 4, "number_moved": 1, "none": 1}
    assert [c.excel_row for c in report.changed] == [3, 4, 5, 6, 7]       # row 2 keeps its date, row 8 is left alone
    assert [c.excel_row for c in report.unrepairable] == [8] and report.existing_dates == 1 and report.existing_equal_end == 0
    assert report.empty_actual_left == 1        # row 7: everything in place, Actual time simply empty


def test_only_the_sheet_part_of_the_file_changes_and_the_original_is_untouched(fixed, tmp_path):
    source, report, _ws = fixed
    with zipfile.ZipFile(source) as a, zipfile.ZipFile(report.output) as b:
        assert [i.filename for i in a.infolist()] == [i.filename for i in b.infolist()]
        assert [n for n in a.namelist() if a.read(n) != b.read(n)] == ["xl/worksheets/sheet1.xml"]
    assert openpyxl.load_workbook(source).worksheets[0].cell(4, P["Actual time"] + 1).value is None      # still shifted


def test_rows_that_are_not_touched_keep_their_exact_numbers(fixed):
    source, report, _ws = fixed
    with zipfile.ZipFile(report.output) as b:
        xml = b.read("xl/worksheets/sheet1.xml")
    assert xml.count(b"<v>224.66666666666666</v>") == 7             # all seven rows: Peso is outside the repaired columns


def test_a_left_shifted_row_gets_its_times_back_with_their_formats(fixed):
    _source, _report, ws = fixed
    row = 4
    actual = ws.cell(row, P["Actual time"] + 1)
    assert actual.value == ACTUAL and actual.number_format == "h:mm:ss"
    assert ws.cell(row, P["Step Change #"] + 1).value == 2
    assert ws.cell(row, P["Step Change #"] + 2).value == dt.datetime(2025, 4, 22)


def test_a_row_with_extra_cells_is_realigned_and_its_process_cells_are_empty(fixed):
    _source, _report, ws = fixed
    row = 5
    assert [ws.cell(row, P[name] + 1).value for name in ("Codice", "Titolo", "Cliente", "Des.Colore", "Color RGB")] == ["C1", "100/2", "MED", "BEIGE", "RGB(1/2/3)"]
    assert ws.cell(row, P["Process"] + 1).value is None and ws.cell(row, P["Process type"] + 1).value is None
    assert ws.cell(row, P["Theoric Time"] + 1).value == THEO and ws.cell(row, P["Time Diff."] + 1).value == DIFF
    assert [ws.cell(row, c).value for c in (28, 29)] == [None, None]


def test_the_dyeing_day_is_the_end_day_in_the_format_of_the_existing_dates(fixed):
    _source, _report, ws = fixed
    new = ws.cell(3, P["Step Change #"] + 2)
    assert new.value == dt.datetime(2025, 4, 22) and new.number_format == DATE_FORMAT and new.alignment.horizontal == "center"
    kept = ws.cell(2, P["Step Change #"] + 2)
    assert kept.value == dt.datetime(2025, 4, 24)                    # an existing date is never changed


def test_a_number_in_the_date_cell_moves_next_to_it(fixed):
    _source, _report, ws = fixed
    assert ws.cell(6, P["Step Change #"] + 2).value == dt.datetime(2025, 4, 22)
    assert ws.cell(6, P["Step Change #"] + 3).value == 10865


def test_a_row_that_does_not_prove_itself_is_left_exactly_as_it_was(fixed):
    source, _report, ws = fixed
    original = openpyxl.load_workbook(source).worksheets[0]
    assert [c.value for c in ws[8]] == [c.value for c in original[8]]


def test_an_empty_actual_time_is_not_filled(fixed):
    _source, _report, ws = fixed
    assert ws.cell(7, P["Actual time"] + 1).value is None and ws.cell(7, P["Time Diff."] + 1).value == "-0:41:37"


def test_nothing_is_lost_without_a_trace_and_the_log_lists_what_was_taken_out(fixed):
    _source, report, _ws = fixed
    log = openpyxl.load_workbook(report.log)
    rows = {r[0]: r for r in log["Changed rows"].iter_rows(min_row=2, values_only=True)}
    assert set(rows) == {3, 4, 5, 6, 7, 8}
    assert "Codice: 1000" in rows[5][6] and "Titolo: 6650" in rows[5][6]
    assert "Time Diff." in rows[4][5] and "Time Diff. is not" in rows[8][6]
    assert log["Summary"]["B4"].value == 7


def test_conditional_formats_widths_and_header_survive(fixed):
    source, report, ws = fixed
    original = openpyxl.load_workbook(source).worksheets[0]
    assert len(ws.conditional_formatting) == len(original.conditional_formatting) == 1
    assert [c.value for c in ws[1]] == [c.value for c in original[1]]


def test_running_the_fix_on_a_fixed_file_changes_nothing(fixed, tmp_path):
    _source, report, _ws = fixed
    again = fix_workbook(report.output, tmp_path / "again.xlsx", tmp_path / "again_log.xlsx")
    assert again.changed == [] and again.kinds[lr.LEFT_SHIFT] == 0 and again.kinds[lr.EXTRA_CELLS] == 0
    with zipfile.ZipFile(report.output) as a, zipfile.ZipFile(again.output) as b:
        assert a.read("xl/worksheets/sheet1.xml") == b.read("xl/worksheets/sheet1.xml")


def test_the_original_can_never_be_overwritten(tmp_path):
    source = build(tmp_path / "PRODUZIONE.xlsx")
    with pytest.raises(ValueError, match="overwrite"):
        fix_workbook(source, output=source)
    with pytest.raises(ValueError, match="overwrite"):
        fix_workbook(source, log=source)


def test_a_file_that_is_not_a_production_report_is_refused(tmp_path):
    path = tmp_path / "other.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["Articolo Filato", "Marca", "TITOLO"])
    book.save(path)
    with pytest.raises(ValueError, match="PRODUZIONE"):
        fix_workbook(path, tmp_path / "o.xlsx", tmp_path / "l.xlsx")


def test_without_any_existing_date_there_is_no_format_to_copy(tmp_path):
    rows = {**ROWS, 2: normal(1), 6: normal(5)}                      # no row has a date in the last column
    path = build(tmp_path / "PRODUZIONE.xlsx", rows)
    with pytest.raises(ValueError, match="date format"):
        fix_workbook(path)


def test_the_command_line_tool_writes_both_files_and_reports(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("fix_produzione", Path(__file__).resolve().parent.parent / "tools" / "fix_produzione.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    source = build(tmp_path / "PRODUZIONE.xlsx")
    assert tool.main([str(source)]) == 0
    out = capsys.readouterr().out
    assert "time cells one column left, fixed : 1" in out and "extra cells, realigned            : 1" in out
    assert (tmp_path / "PRODUZIONE_fixed.xlsx").exists() and (tmp_path / "PRODUZIONE_fix_log.xlsx").exists()
    assert tool.main([str(tmp_path / "missing.xlsx")]) == 1
