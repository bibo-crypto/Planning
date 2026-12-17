"""Re-dye signals (Ordine L, Codice RI/AR/AY, T.C blind bath) and the findings/figures on rows that are out of place."""
import datetime as dt
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

from calculate.analysis import checks_files, insights, readers
from calculate.analysis.findings import Severity
from calculate.analysis.produzione_fix import fix_workbook
from calculate.analysis.settings import make

NOW = datetime(2026, 12, 8, 10, 0)
SETTINGS = make(now=NOW)
HEADER = ["Machine", "Machine Name", "Ordine", "Bagno", "Partia Col", "Rilavorazione", "Peso", "Bagno Pieno", "Bagno ridotto",
          "Consume acqua", "Codice", "Titolo", "Cliente", "Des.Colore", "Color RGB", "Process", "Process type", "Start", "End",
          "Theoric Time", "Actual time", "Time Diff.", "Adds #", "Alarms #", "Manual Op.s #", "Step Change #", None, None, None]
P = {name: index for index, name in enumerate(HEADER) if name}
START, END = "22.04.25   06:00:00 am", "22.04.25   03:00:00 pm"          # a run inside one day: its dyeing day is not in doubt
THEO, ACTUAL, DIFF = dt.time(8, 42), dt.time(9, 57, 42), dt.time(1, 15, 42)      # real time is 75 min over theoretical


def row(n=1, ordine="D-1", codice="C1", ptype="Nuovo [1]", rilav=0, date=None, machine="MC08"):
    return ["3303", machine, ordine, "S1", f"P{n}", rilav, 100, None, None, 8000, codice, "100/2", "MED", "BEIGE", "RGB(1/2/3)",
            "Tintura [1]", ptype, START, END, THEO, ACTUAL, DIFF, 0, 17, 6, 2, date, None, None]


def left(n):
    r = row(n)
    r[P["Actual time"]:P["Step Change #"] + 2] = [None, ACTUAL, DIFF, 0, 17, 6, 2, None]
    return r


def extra(n):
    r = row(n)
    return r[:10] + [1000, 6650, "C1", "100/2", "MED", "BEIGE", "RGB(1/2/3)", START, END, START, None, END, THEO, ACTUAL, DIFF, 0, 17, 6, 2]


def empty_actual(n):
    r = row(n)
    r[P["Actual time"]], r[P["Time Diff."]] = None, "-0:41:37"
    return r


def table(tmp_path: Path, rows: list, name="PRODUZIONE.xlsx"):
    path = tmp_path / name
    pd.DataFrame([HEADER] + rows).to_excel(path, header=False, index=False)
    return readers.read_table("produzione", path)


def figures(tmp_path, rows):
    return insights.build_production_insights(table(tmp_path, rows), SETTINGS)


# ----------------------------------------------------------------------------- re-dye
def test_each_redye_signal_is_recognised_and_a_blind_bath_is_left_out(tmp_path):
    rows = [row(1, ordine="L-00503435-001"),                          # an official re-dye with its own Dispo
            row(2, codice="001821  RI"), row(3, codice="000284 AR"), row(4, codice="000739 AY"),
            row(5, codice="T00203 T.C", ptype="Ritintura [2]"),          # a blind bath, even though its process says Ritintura
            row(6, ptype="Ritinto da Bagnato [4]"), row(7, rilav=1)] + [row(i) for i in range(8, 11)]
    result = figures(tmp_path, rows)
    assert result.runs_blind_bath == 1
    assert result.redye_signals == {"Ordine starts with L": 1, "Codice ends in RI/AR/AY": 3,
                                    "Process type Ritintura / Ritinto": 1, "Rilavorazione flag": 1}
    assert result.machines.loc["MC08", "redye_share"] == pytest.approx(6 / 9)      # the blind bath is in neither count


def test_a_codice_that_only_contains_ri_is_not_a_redye(tmp_path):
    result = figures(tmp_path, [row(1, codice="RIGA 12"), row(2, codice="PRIMA"), row(3)])
    assert result.machines.loc["MC08", "redye_share"] == 0


def test_the_suffixes_come_from_the_settings(tmp_path):
    custom = make(now=NOW, redye_codice_suffixes=("ZZ",))
    result = insights.build_production_insights(table(tmp_path, [row(1, codice="A ZZ"), row(2, codice="B RI")]), custom)
    assert result.machines.loc["MC08", "redye_share"] == 0.5


# ----------------------------------------------------------------------------- rows out of place
def test_rows_out_of_place_are_realigned_before_the_figures_are_taken(tmp_path):
    rows = [row(1), left(2), extra(3), empty_actual(4)]
    result = figures(tmp_path, rows)
    assert (result.runs_used, result.runs_repaired, result.runs_excluded) == (4, 2, 0)
    assert result.runs_time_rebuilt == 1 and result.runs_with_times == 4
    machine = result.machines.loc["MC08"]
    assert machine.alarms_per_run == 17 and machine.manual_per_run == 6              # not the add count, not a step count
    assert machine.median_over_min == pytest.approx(75.7, abs=0.1) or machine.median_over_min == pytest.approx(75, abs=1)


def test_an_empty_actual_time_is_rebuilt_as_theoric_plus_diff(tmp_path):
    result = figures(tmp_path, [empty_actual(1)])
    assert result.machines.loc["MC08", "median_over_min"] == pytest.approx(-(41 + 37 / 60), abs=0.01)


def test_figures_are_the_same_from_the_raw_file_and_from_the_fixed_file(tmp_path):
    rows = [row(1, date=dt.datetime(2025, 4, 22)), left(2), extra(3), empty_actual(4), row(5, ordine="L-1")]
    raw = table(tmp_path, rows)
    fixed_path = fix_workbook(raw.path).output
    cols = ["runs", "kg", "median_over_min", "alarms_per_run", "manual_per_run", "redye_share", "water_per_kg"]
    a = insights.build_production_insights(raw, SETTINGS)
    b = insights.build_production_insights(readers.read_table("produzione", fixed_path), SETTINGS)
    assert a.machines[cols].equals(b.machines[cols]) and a.months.equals(b.months)
    assert (a.runs_repaired, b.runs_repaired) == (2, 0)


def test_a_row_that_cannot_be_realigned_is_left_out_and_counted(tmp_path):
    bad = left(3)
    bad[P["Actual time"] + 2] = dt.time(3, 0)
    result = figures(tmp_path, [row(1), bad])
    assert (result.runs_used, result.runs_excluded) == (1, 1)


# ----------------------------------------------------------------------------- findings
def test_findings_name_each_kind_of_misplaced_row_and_the_missing_dyeing_day(tmp_path):
    rows = [row(1, date=dt.datetime(2025, 4, 22)), row(2), left(3), extra(4), row(5, date=10865), empty_actual(6)]
    found = {}
    for check in (checks_files.check_produzione_shifted, checks_files.check_produzione_times_shifted,
                  checks_files.check_produzione_dyeing_day, checks_files.check_produzione_actual_empty):
        for finding in check(table(tmp_path, rows), SETTINGS):
            found[finding.check] = finding
    assert set(found) == {"produzione.shifted_columns", "produzione.times_shifted_left", "produzione.no_dyeing_day",
                          "produzione.actual_time_empty"}
    assert found["produzione.shifted_columns"].count == 1 and "1 row with shifted cells" in found["produzione.shifted_columns"].title
    assert found["produzione.times_shifted_left"].count == 1
    assert found["produzione.no_dyeing_day"].count == 5 and "1 row holds a number" in found["produzione.no_dyeing_day"].detail
    assert found["produzione.actual_time_empty"].count == 1 and found["produzione.actual_time_empty"].severity is Severity.LOW


def test_a_fixed_file_has_none_of_the_layout_findings(tmp_path):
    raw = table(tmp_path, [row(1, date=dt.datetime(2025, 4, 22)), left(2), extra(3), row(4)])
    fixed = readers.read_table("produzione", fix_workbook(raw.path).output)
    for check in (checks_files.check_produzione_shifted, checks_files.check_produzione_times_shifted,
                  checks_files.check_produzione_dyeing_day):
        assert check(fixed, SETTINGS) == []


def test_a_clean_in_place_report_raises_no_layout_finding(tmp_path):
    clean = table(tmp_path, [row(i, date=dt.datetime(2025, 4, 22)) for i in range(1, 6)])
    for check in (checks_files.check_produzione_shifted, checks_files.check_produzione_times_shifted,
                  checks_files.check_produzione_dyeing_day, checks_files.check_produzione_actual_empty):
        assert check(clean, SETTINGS) == []


def test_a_machine_code_written_with_two_names_is_flagged_on_the_odd_rows(tmp_path):
    rows = [row(i) for i in range(1, 8)] + [row(8, machine="MC07")]
    found = checks_files.check_produzione_machine_names(table(tmp_path, rows), SETTINGS)
    assert found[0].count == 1 and found[0].examples == ("Partita Col P8: code 3303 is MC07 here, MC08 in the other rows of that code",)
    assert checks_files.check_produzione_machine_names(table(tmp_path, rows[:7], "other.xlsx"), SETTINGS) == []
