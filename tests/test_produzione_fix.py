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
START, END = "22.04.25   06:00:00 am", "22.04.25   03:00:00 pm"          # a run inside one day: its dyeing day is not in doubt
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


# ----------------------------------------------------------------------------- runs that cross midnight, and the audit sheets
C_START, C_END = "21.04.25   11:27:26 pm", "22.04.25   09:25:08 am"


def crossing(n, date=None):
    row = normal(n, date)
    row[P["Start"]], row[P["End"]] = C_START, C_END
    return row


def crossing_rows(dated_by_end: int, dated_by_start: int = 0) -> dict:
    rows = {}
    for i in range(dated_by_end):
        rows[2 + i] = crossing(i + 1, dt.datetime(2025, 4, 22))               # dated by its End day
    for i in range(dated_by_start):
        rows[2 + dated_by_end + i] = crossing(100 + i, dt.datetime(2025, 4, 21))      # dated by its Start day
    rows[2 + dated_by_end + dated_by_start] = crossing(900)                    # the run without a date
    return rows


def last_row(rows):
    return max(rows)


def test_a_run_that_crosses_midnight_is_filled_when_the_file_proves_the_end_day_rule(tmp_path):
    rows = crossing_rows(30)
    report = fix_workbook(build(tmp_path / "PRODUZIONE.xlsx", rows))
    ws = openpyxl.load_workbook(report.output).worksheets[0]
    assert ws.cell(last_row(rows), P["Step Change #"] + 2).value == dt.datetime(2025, 4, 22)
    assert report.dates["filled"] == 1 and report.review == [] and report.date_rule.crossing == (30, 30)
    changed = openpyxl.load_workbook(report.log)["Changed rows"]
    basis = [r[7] for r in changed.iter_rows(min_row=2, values_only=True)]
    assert "30 of 30 runs that cross midnight are dated by their End day (100.0%)" in basis[0]


def test_a_run_that_crosses_midnight_is_left_for_review_when_the_dated_rows_disagree(tmp_path):
    rows = crossing_rows(20, dated_by_start=10)                                 # 20 of 30: the End rule is not proven
    report = fix_workbook(build(tmp_path / "PRODUZIONE.xlsx", rows))
    ws = openpyxl.load_workbook(report.output).worksheets[0]
    undated = last_row(rows)
    assert ws.cell(undated, P["Step Change #"] + 2).value is None                    # nothing was invented
    assert report.dates["review"] == 1 and [r.excel_row for r in report.review] == [undated]
    book = openpyxl.load_workbook(report.log)
    review = list(book["Review"].iter_rows(min_row=2, values_only=True))
    assert review == [(undated, "P900", "MC08", C_START, C_END, review[0][5])]
    assert "not confirmed" in review[0][5] and "20 of 30" in review[0][5]
    summary = {r[0]: r[1] for r in book["Summary"].iter_rows(values_only=True) if r[0]}
    assert summary["Rows left for REVIEW (dyeing day not written, see the Review sheet)"] == 1
    assert summary["Evidence for runs that cross midnight"].startswith("20 of 30 runs that cross midnight")


def test_without_a_single_dated_crossing_run_the_rule_is_not_assumed(tmp_path):
    rows = {2: normal(1, dt.datetime(2025, 4, 22)), 3: crossing(2)}                  # a same-day dated row says nothing about crossings
    report = fix_workbook(build(tmp_path / "PRODUZIONE.xlsx", rows))
    assert report.dates["review"] == 1 and openpyxl.load_workbook(report.output).worksheets[0].cell(3, P["Step Change #"] + 2).value is None


def test_the_review_row_keeps_everything_else_untouched(tmp_path):
    rows = {2: normal(1, dt.datetime(2025, 4, 22)), 3: crossing(2, date=10865)}      # a number in the cell of an unproven crossing run
    path = build(tmp_path / "PRODUZIONE.xlsx", rows)
    report = fix_workbook(path)
    with zipfile.ZipFile(path) as a, zipfile.ZipFile(report.output) as b:
        assert a.read("xl/worksheets/sheet1.xml") == b.read("xl/worksheets/sheet1.xml")     # not a byte changed
    assert report.changed == [] and report.dates["review"] == 1


def test_the_log_gives_the_original_and_final_value_the_type_and_the_reason_of_every_changed_cell(fixed):
    _source, report, _ws = fixed
    sheet = openpyxl.load_workbook(report.log)["Cell changes"]
    rows = [r for r in sheet.iter_rows(min_row=2, values_only=True)]
    assert [c.value for c in sheet[1]] == ["Excel row", "Partia Col", "Column", "Original value", "Final value", "Correction type", "Reason"]
    by = {(r[0], r[2]): r for r in rows}
    actual = by[(4, "Actual time")]                                                 # the left-shifted row
    assert actual[3] == "(empty)" and actual[4] == "09:57:42" and actual[5].startswith("Realigned: the time cells were one column to the left")
    assert "Time Diff. = Actual time - Theoric Time holds after the move" in actual[6]
    day = by[(3, "Dyeing day (last column)")]
    assert day[3] == "(empty)" and day[4] == "2025-04-22" and day[5] == "Dyeing day filled from End" and day[6].startswith("same day")
    moved = by[(6, "Column after the dyeing day")]
    assert moved[3] == "(empty)" and moved[4] == "10865" and "moved here" in moved[5]
    assert (2, "Dyeing day (last column)") not in by                                # a date that was already there is not a change
    assert len(by) == len(rows)
