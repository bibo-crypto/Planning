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
START, END = "22.04.25   06:00:00 am", "22.04.25   03:00:00 pm"          # a run inside one day: its dyeing day is not in doubt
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


# ----------------------------------------------------------------------------- which day a run that crosses midnight is dated by
CROSSING_START, CROSSING_END = "21.04.25   11:27:26 pm", "22.04.25   09:25:08 am"


def crossing(date=None):
    row = normal(date)
    row[P["Start"]], row[P["End"]] = CROSSING_START, CROSSING_END
    return row


def test_a_run_inside_one_day_is_dated_without_any_rule():
    outcome = lr.repair_row(left_shifted(), LAYOUT, fill_date=True)
    assert outcome.values[LAYOUT.date] == dt.datetime(2025, 4, 22) and outcome.date == "filled"
    assert outcome.day_basis.startswith("same day")


def test_a_run_that_crosses_midnight_is_left_for_review_when_nothing_proves_the_rule():
    outcome = lr.repair_row(crossing(), LAYOUT, fill_date=True)
    assert outcome.date == "review" and outcome.values[LAYOUT.date] is None
    assert "not confirmed" in outcome.day_basis and "no row that crosses midnight has a date yet" in outcome.day_basis
    weak = lr.DateRule((29, 29))                                   # perfect, but too few examples
    assert lr.repair_row(crossing(), LAYOUT, fill_date=True, date_rule=weak).date == "review"


def test_a_run_that_crosses_midnight_takes_its_end_day_when_the_file_proves_it():
    rule = lr.DateRule((1084, 1069))
    outcome = lr.repair_row(crossing(), LAYOUT, fill_date=True, date_rule=rule)
    assert outcome.date == "filled" and outcome.values[LAYOUT.date] == dt.datetime(2025, 4, 22)
    assert "1,069 of 1,084" in outcome.day_basis and "98.6%" in outcome.day_basis


@pytest.mark.parametrize("dated, by_end, confirmed", [(29, 29, False), (30, 30, True), (50, 49, True), (50, 48, False), (100, 97, False),
                                                      (1084, 1069, True), (0, 0, False)])
def test_the_rule_needs_enough_dated_runs_and_a_high_agreement(dated, by_end, confirmed):
    assert lr.DateRule((dated, by_end)).crossing_confirmed is confirmed


def test_the_rule_is_learned_from_the_dated_runs_that_cross_midnight_only():
    rows = ([crossing(dt.datetime(2025, 4, 22))] * 3 + [crossing(dt.datetime(2025, 4, 21))]          # 3 of 4 by End day
            + [normal(dt.datetime(2025, 4, 22))] * 5                                                  # same-day runs say nothing about crossing
            + [crossing()])                                                                           # no date yet: not evidence
    assert lr.learn_date_rule(rows, LAYOUT).crossing == (4, 3)


def test_a_number_in_the_date_cell_of_a_run_left_for_review_stays_where_it_is():
    outcome = lr.repair_row(crossing(date=10865), LAYOUT, fill_date=True)
    assert outcome.date == "review" and outcome.values[LAYOUT.date] == 10865 and outcome.values[LAYOUT.date + 1] is None


def test_an_unreadable_start_cannot_be_called_a_same_day_run():
    row = normal()
    row[P["Start"]] = "not a date"
    assert lr.repair_row(row, LAYOUT, fill_date=True).date == "review"
    assert lr.repair_row(row, LAYOUT, fill_date=True, date_rule=lr.DateRule((100, 100))).date == "filled"
