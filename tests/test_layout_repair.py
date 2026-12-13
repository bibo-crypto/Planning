"""PRODUZIONE rows that are out of place are put back under their headers, and only when the row proves itself."""
import datetime as dt

import pandas as pd
import pytest

from calculate.analysis import layout_repair as lr

HEADER = ["Machine", "Machine Name", "Ordine", "Bagno", "Partia Col", "Rilavorazione", "Peso", "Bagno Pieno", "Bagno ridotto",
          "Consume acqua", "Codice", "Titolo", "Cliente", "Des.Colore", "Color RGB", "Process", "Process type", "Start", "End",
          "Theoric Time", "Actual time", "Time Diff.", "Adds #", "Alarms #", "Manual Op.s #", "Step Change #", "_col26", "_col27", "_col28"]
P = {name: index for index, name in enumerate(HEADER)}
LAYOUT = lr.Layout.from_columns(HEADER)
START, END = "21.04.25   11:27:26 pm", "22.04.25   09:25:08 am"
THEO, ACTUAL, DIFF = dt.time(8, 42), dt.time(9, 57, 42), dt.time(1, 15, 42)
FRONT = [3303, "MC08", "D-1", "S1", "P1", 0, 129, None, None, 1000]


def normal(date=None):
    return FRONT + ["C1", "100/2", "MED", "BEIGE", "RGB(1/2/3)", "Tintura [1]", "Nuovo [1]", START, END,
                    THEO, ACTUAL, DIFF, 0, 17, 6, 2, date, None, None]


def left_shifted(theo=THEO, actual=ACTUAL, diff=DIFF):
    return FRONT + ["C1", "100/2", "MED", "BEIGE", "RGB(1/2/3)", "Tintura [1]", "Nuovo [1]", START, END,
                    theo, None, actual, diff, 0, 17, 6, 2, None, None]


def extra_cells():
    return FRONT + [1000, 6650, "C1", "100/2", "MED", "BEIGE", "RGB(1/2/3)", START, END, START, None, END,
                    THEO, ACTUAL, DIFF, 0, 17, 6, 2]


def test_a_row_that_is_in_place_is_not_touched():
    row = normal()
    outcome = lr.repair_row(row, LAYOUT)
    assert outcome.kind == lr.OK and outcome.values == row and outcome.source_of == {} and outcome.dropped == []


def test_a_row_shifted_one_column_left_gets_its_times_back(  ):
    outcome = lr.repair_row(left_shifted(), LAYOUT)
    assert outcome.kind == lr.LEFT_SHIFT
    assert outcome.values[P["Actual time"]:P["Step Change #"] + 2] == [ACTUAL, DIFF, 0, 17, 6, 2, None]
    assert outcome.values[:P["Actual time"]] == left_shifted()[:P["Actual time"]]
    assert outcome.source_of[P["Actual time"]] == P["Time Diff."] and outcome.source_of[P["Step Change #"]] == P["Step Change #"] + 1
    assert outcome.dropped == []


def test_a_row_with_extra_cells_is_realigned_and_what_is_dropped_is_listed():
    outcome = lr.repair_row(extra_cells(), LAYOUT)
    assert outcome.kind == lr.EXTRA_CELLS
    v = outcome.values
    assert v[P["Codice"]:P["Color RGB"] + 1] == ["C1", "100/2", "MED", "BEIGE", "RGB(1/2/3)"]
    assert v[P["Process"]] is None and v[P["Process type"]] is None
    assert (v[P["Start"]], v[P["End"]]) == (START, END)
    assert v[P["Theoric Time"]:P["Step Change #"] + 1] == [THEO, ACTUAL, DIFF, 0, 17, 6, 2]
    assert v[P["Step Change #"] + 1:] == [None, None, None]
    assert dict(outcome.dropped) == {P["Codice"]: 1000, P["Codice"] + 1: 6650, P["Theoric Time"]: START, P["Time Diff."]: END}


def test_a_repair_that_does_not_prove_itself_is_refused_and_the_row_is_left_alone():
    row = left_shifted(diff=dt.time(3, 0))                    # Diff is not Actual - Theoric
    outcome = lr.repair_row(row, LAYOUT)
    assert outcome.kind == lr.UNREPAIRABLE and outcome.values == row and "Time Diff." in outcome.reason


def test_an_empty_actual_time_with_the_other_cells_in_place_is_not_a_shift():
    row = normal()
    row[P["Actual time"]] = None
    row[P["Time Diff."]] = "-0:41:37"                          # text, like the report writes a negative time
    assert lr.repair_row(row, LAYOUT).kind == lr.OK


def test_a_counter_stored_as_0_0_is_not_taken_for_a_time():
    row = normal()
    row[P["Actual time"]] = None
    row[P["Adds #"]] = 0.0
    assert lr.repair_row(row, LAYOUT).kind == lr.OK


def test_times_stored_as_day_fractions_are_recognised():
    outcome = lr.repair_row(left_shifted(theo=0.518056, actual=0.408831, diff="-2:37:17"), LAYOUT)
    assert outcome.kind == lr.LEFT_SHIFT and outcome.values[P["Time Diff."]] == "-2:37:17"


# ----------------------------------------------------------------------------- the date column
def test_the_date_is_the_end_day_and_is_filled_only_when_asked():
    assert lr.repair_row(left_shifted(), LAYOUT).values[LAYOUT.date] is None
    outcome = lr.repair_row(left_shifted(), LAYOUT, fill_date=True)
    assert outcome.values[LAYOUT.date] == dt.datetime(2025, 4, 22) and outcome.date == "filled"
    assert outcome.source_of[LAYOUT.date] is None


def test_an_existing_date_is_kept_even_when_it_is_not_the_end_day():
    outcome = lr.repair_row(normal(date=dt.datetime(2025, 4, 24)), LAYOUT, fill_date=True)
    assert outcome.values[LAYOUT.date] == dt.datetime(2025, 4, 24) and outcome.date == "kept"


def test_a_number_in_the_date_cell_moves_next_door_and_the_date_takes_its_place():
    outcome = lr.repair_row(normal(date=10865), LAYOUT, fill_date=True)
    assert outcome.values[LAYOUT.date] == dt.datetime(2025, 4, 22) and outcome.values[LAYOUT.date + 1] == 10865
    assert outcome.date == "number_moved" and outcome.source_of[LAYOUT.date + 1] == LAYOUT.date


def test_without_a_readable_end_nothing_is_invented():
    row = normal()
    row[P["End"]] = "not a date"
    outcome = lr.repair_row(row, LAYOUT, fill_date=True)
    assert outcome.values[LAYOUT.date] is None and outcome.date == "no_end"


# ----------------------------------------------------------------------------- tables
def test_repair_frame_repairs_a_copy_and_reports_each_row():
    frame = pd.DataFrame([normal(), left_shifted(), extra_cells()], columns=HEADER, index=[7, 8, 9], dtype=object)
    before = frame.copy()
    fixed, kinds = lr.repair_frame(frame, fill_date=True)
    assert list(kinds) == [lr.OK, lr.LEFT_SHIFT, lr.EXTRA_CELLS] and list(fixed.index) == [7, 8, 9]
    assert fixed.loc[8, "Actual time"] == ACTUAL and fixed.loc[9, "Cliente"] == "MED" and fixed.loc[9, "Process type"] is None
    assert frame.equals(before)                                           # the input is not changed


def test_repair_frame_needs_every_header_it_uses():
    assert lr.repair_frame(pd.DataFrame([[1, 2]], columns=["a", "b"])) is None
