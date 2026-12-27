"""Production figures and the decisions drawn from them: planted effects are found, ordinary data is left alone."""
import datetime as dt
from pathlib import Path

import pandas as pd
import pytest

from calculate.analysis import checks_insights as rules, insights, readers
from calculate.analysis.settings import make

NOW = dt.datetime(2026, 12, 8, 10, 0)
SETTINGS = make(now=NOW)
HEADER = ["Machine Name", "Peso", "Start", "Theoric Time", "Actual time", "Alarms #", "Manual Op.s #", "Consume acqua",
          "Process type", "Rilavorazione", "Cliente", "Color RGB", "Partia Col", "Codice", "End"]


def minutes(value: int) -> dt.time:
    return dt.time(value // 60 % 24, value % 60)


def run(machine, over=0, theo=600, alarms=10, kg=100, water_per_kg=80, redye=False, customer="CUST", start=None,
        rgb="RGB(1/2/3)", actual=True, code="C"):
    start = start or dt.datetime(2026, 5, 4, 8, 0)
    return [machine, kg, start.strftime("%d.%m.%y %I:%M:%S %p"), minutes(theo), minutes(theo + over) if actual else None,
            alarms, 2, kg * water_per_kg, "Ritintura [2]" if redye else "Nuovo [1]", 1 if redye else 0, customer, rgb, "P", code,
            (start + dt.timedelta(hours=9)).strftime("%d.%m.%y %I:%M:%S %p")]


def build(tmp_path: Path, rows: list[list]) -> insights.ProductionInsights:
    path = tmp_path / "PRODUZIONE.xlsx"
    pd.DataFrame([HEADER] + rows).to_excel(path, header=False, index=False)
    return insights.build_production_insights(readers.read_table("produzione", path), SETTINGS)


def fleet(machines=("MC01", "MC02", "MC03", "MC04"), n=40, **kw):
    return [run(m, **kw) for m in machines for _ in range(n)]


def ids(found):
    return {f.check for f in found}


# ----------------------------------------------------------------------------- durations
@pytest.mark.parametrize("cell, seconds", [(dt.time(7, 6, 38), 25598), ("-2:26:26", -8786), ("1:30", 5400),
                                           (dt.timedelta(hours=2), 7200), ("0:00:00", 0), (0.5, 43200), (0.518056, 44760)])
def test_durations_are_read_from_time_cells_text_and_timedeltas(cell, seconds):
    assert readers.to_seconds(pd.Series([cell])).iloc[0] == pytest.approx(seconds, abs=1)


@pytest.mark.parametrize("cell", [dt.datetime(2026, 1, 1, 7, 0), "abc", "1:2:3:4", None, float("nan"), 500.0])
def test_a_value_that_is_not_a_duration_is_nan(cell):
    assert pd.isna(readers.to_seconds(pd.Series([cell], dtype=object)).iloc[0])


# ----------------------------------------------------------------------------- the figures
def test_machine_figures_use_actual_minus_theoretical_and_skip_runs_without_an_actual_time(tmp_path):
    rows = [run("MC01", over=-60) for _ in range(5)] + [run("MC01", actual=False) for _ in range(3)]
    result = build(tmp_path, rows)
    machine = result.machines.loc["MC01"]
    assert machine.runs == 8 and machine.runs_with_times == 5
    assert machine.median_over_min == -60 and round(machine.over_pct, 1) == -10.0
    assert result.runs_with_times == 5


def test_shifted_rows_are_left_out_and_counted(tmp_path):
    shifted = run("MC01", customer="MED-CASEY", rgb="MED-CASEY")
    shifted[HEADER.index("Process type")] = "RGB(224/210/175)"
    result = build(tmp_path, [run("MC01") for _ in range(4)] + [shifted])
    assert (result.runs_total, result.runs_used, result.runs_excluded) == (5, 4, 1)
    assert "MED-CASEY" not in result.customers.index


def test_a_redye_is_a_ritintura_process_or_a_rework_flag(tmp_path):
    rows = [run("MC01") for _ in range(6)] + [run("MC01", redye=True)]
    flagged = run("MC01")
    flagged[HEADER.index("Rilavorazione")] = 1
    result = build(tmp_path, rows + [flagged])
    assert result.machines.loc["MC01", "redye_share"] == pytest.approx(2 / 8)


def test_redye_weight_is_excluded_from_production_kg_but_kept_in_redye_share(tmp_path):
    result = build(tmp_path, [run("MC01", kg=100), run("MC01", kg=10, redye=True)])

    assert result.machines.loc["MC01", "kg"] == pytest.approx(100)
    assert result.plant["kg"] == pytest.approx(100)
    assert result.redye_kg_excluded == pytest.approx(10)
    assert result.machines.loc["MC01", "redye_share"] == pytest.approx(0.5)


def test_customer_variants_are_fuzzily_normalized_to_the_primary_customers():
    assert insights.customer_group("SHARAB") == "SHARABATI"
    assert insights.customer_group("NAGA TEX - ORD. 01") == "NAGA"
    assert insights.customer_group("Albini Factory") == "MED"
    assert insights.customer_group("ELVY PO 1519") == "ELVY"
    assert insights.customer_group("ICA ORD. 08") == "ICA"


def test_water_per_kg_is_total_water_over_total_kg_not_a_mean_of_ratios(tmp_path):
    result = build(tmp_path, [run("MC01", kg=10, water_per_kg=200), run("MC01", kg=990, water_per_kg=80)])
    assert result.machines.loc["MC01", "water_per_kg"] == pytest.approx((2000 + 79200) / 1000)


def test_customer_and_month_water_per_kg_use_valid_weighted_totals(tmp_path):
    rows = ([run("MC01", customer="MED", kg=10, water_per_kg=200),
             run("MC01", customer="MED", kg=990, water_per_kg=80)]
            + [run("MC01", customer="MED", kg=0) for _ in range(28)])
    result = build(tmp_path, rows)
    expected = (2000 + 79200) / 1000
    assert result.customers.loc["MED", "water_per_kg"] == pytest.approx(expected)
    assert result.customer_monthly.loc[("2026-05", "MED"), "water_per_kg"] == pytest.approx(expected)
    assert result.months.loc["2026-05", "water_per_kg"] == pytest.approx(expected)


def test_consume_acqua_zero_rows_use_matching_machine_and_code_median(tmp_path):
    rows = ([run("MC01", customer="MED", water_per_kg=1, code="A"),
             run("MC01", customer="MED", water_per_kg=3, code="A")]
            + [run("MC01", customer="MED", water_per_kg=0, code="A") for _ in range(28)]
            + [run("MC01", customer="MED", water_per_kg=0, code="B"),
               run("MC02", customer="MED", water_per_kg=9, code="A")])
    result = build(tmp_path, rows)

    assert result.water_rows_imputed == 28
    assert result.machines.loc["MC01", "consume_acqua"] == pytest.approx(6000)
    assert result.machines.loc["MC02", "consume_acqua"] == pytest.approx(900)
    assert result.customers.loc["MED", "consume_acqua"] == pytest.approx(6900)
    assert result.customer_monthly.loc[("2026-05", "MED"), "consume_acqua"] == pytest.approx(6900)
    assert result.months.loc["2026-05", "consume_acqua"] == pytest.approx(6900)
    assert result.plant["consume_acqua"] == pytest.approx(6900)


def test_customers_with_few_runs_are_not_listed(tmp_path):
    result = build(tmp_path, [run("MC01", customer="BIG") for _ in range(31)] + [run("MC01", customer="SMALL") for _ in range(5)])
    assert list(result.customers.index) == ["BIG"]


@pytest.mark.parametrize(("name", "expected"), [
    ("ALBINI", "MED"),
    ("ALBINI-PROVA", "MED"),
    ("Albini (Factory)", "MED"),
    ("MY MED-PROVA", "MED"),
    ("EL KAMAL - LETTER 9", "EL KAMAL"),
    ("EL KAMAL-(LETTER 78)", "EL KAMAL"),
    ("EL KAMAL (LETTER 108)", "EL KAMAL"),
    ("AL KAMAL", "EL KAMAL"),
    ("AL-KAMAL", "EL KAMAL"),
    ("AL- KAMAL", "EL KAMAL"),
    ("ELKAMAL", "EL KAMAL"),
    ("KAMAL", "EL KAMAL"),
    ("SHARABATI-EXTRA", "SHARABATI"),
    ("SHARBATI", "SHARABATI"),
    ("EXTRA SHARABATI", "SHARABATI"),
    ("EXTRA-ELVY-NEW", "ELVY"),
    ("ELV", "ELVY"),
    ("ENVA TEST", "ENVA"),
    (" ICA ", "ICA"),
    ("-X", "-X"),
    ("A-B-C", "A"),
    ("NAGA-X", "NAGA"),
    ("NAGATEX", "NAGA"),
    ("NAGATEX-TEST", "NAGA"),
    ("NAGA", "NAGA"),
])
def test_known_customer_name_variants_are_grouped(name, expected):
    assert insights.customer_group(name) == expected


def test_month_specific_customer_and_machine_frames_keep_active_entities(tmp_path):
    rows = ([run("MC01", customer="BIG", start=dt.datetime(2026, 9, 10, 8, 0)) for _ in range(4)]
            + [run("MC02", customer="OTHER", start=dt.datetime(2026, 10, 10, 8, 0)) for _ in range(3)])
    result = build(tmp_path, rows)
    assert set(result.customer_monthly.index.get_level_values("month")) == {"2026-09", "2026-10"}
    assert set(result.customer_monthly.index.get_level_values("customer")) == {"BIG", "OTHER"}
    assert set(result.machine_monthly.index.get_level_values("machine")) == {"MC01", "MC02"}
    assert {"median_over_min", "median_theo_min", "over_pct"} <= set(result.machine_monthly.columns)


def test_machine_month_view_retains_time_difference_and_theoretical_percentage(tmp_path):
    result = build(tmp_path, [run("MC01", over=-60, theo=600)])
    row = result.machine_monthly.loc[("2026-05", "MC01")]
    assert row["median_over_min"] == -60
    assert row["median_theo_min"] == 600
    assert row["over_pct"] == pytest.approx(-10)


def test_monthly_customer_rows_include_one_run_customers_and_merge_albini_into_med(tmp_path):
    september = dt.datetime(2026, 9, 3, 8, 0)
    october = dt.datetime(2026, 10, 3, 8, 0)
    rows = [run("MC01", customer="MED", start=september) for _ in range(30)]
    rows += [run("MC01", customer="ALBINI", start=october), run("MC01", customer="TINY", start=october)]
    result = build(tmp_path, rows)

    assert result.customers.loc["MED", "runs"] == 31
    assert list(result.customers_all.index) == ["MED", "TINY"]
    assert list(result.customer_monthly.index) == [
        ("2026-09", "MED"),
        ("2026-10", "MED"),
        ("2026-10", "TINY"),
    ]
    assert list(result.customers_by_month.index) == [("2026-09", "MED"), ("2026-10", "MED")]
    assert result.machine_monthly.equals(result.machines_by_month)


def test_known_customer_variants_are_merged_in_monthly_and_full_views(tmp_path):
    rows = ([run("MC01", customer="EL KAMAL (LETTER 108)", start=dt.datetime(2026, 9, 10, 8, 0)) for _ in range(10)]
            + [run("MC02", customer="AL- KAMAL", start=dt.datetime(2026, 10, 10, 8, 0)) for _ in range(10)]
            + [run("MC01", customer="MED-PROVA", start=dt.datetime(2026, 9, 10, 8, 0)) for _ in range(12)]
            + [run("MC02", customer="ALBINI (EXTRA)", start=dt.datetime(2026, 10, 10, 8, 0)) for _ in range(12)])
    result = build(tmp_path, rows)
    assert result.customers_all.loc["EL KAMAL", "runs"] == 20
    assert result.customers_all.loc["MED", "runs"] == 24
    assert set(result.customer_monthly.index.get_level_values("customer")) == {"EL KAMAL", "MED"}


def test_customer_spelling_variants_merge_into_the_same_summary_rows(tmp_path):
    rows = ([run("MC01", customer="SHARABATI") for _ in range(15)]
            + [run("MC02", customer="SHARBATI") for _ in range(15)]
            + [run("MC03", customer="ELVY") for _ in range(15)]
            + [run("MC04", customer="ELV") for _ in range(15)]
            + [run("MC05", customer=name) for name in ("AL KAMAL", "AL-KAMAL", "EL KAMAL", "ELKAMAL", "KAMAL")
               for _ in range(6)])
    result = build(tmp_path, rows)

    assert result.customers_all["runs"].to_dict() == {"EL KAMAL": 30, "ELVY": 30, "SHARABATI": 30}
    assert set(result.customer_monthly.index.get_level_values("customer")) == {"EL KAMAL", "ELVY", "SHARABATI"}


def test_naga_and_nagatex_production_are_grouped_as_one_customer(tmp_path):
    rows = [run("MC01", customer="NAGA") for _ in range(12)]
    rows.extend(run("MC01", customer="NAGATEX") for _ in range(13))
    result = build(tmp_path, rows)
    assert list(result.customers_all.index) == ["NAGA"]
    assert result.customers_all.loc["NAGA", "runs"] == 25


def test_a_file_without_the_needed_columns_gives_no_figures(tmp_path):
    path = tmp_path / "PRODUZIONE.xlsx"
    pd.DataFrame([["Machine Name", "Start", "Partia Col", "Codice", "End", "Color RGB", "Process type", "Peso2"],
                  ["MC01", "x", "1", "c", "e", "RGB(1/1/1)", "Nuovo", 1]]).to_excel(path, header=False, index=False)
    assert insights.build_production_insights(readers.read_table("produzione", path), SETTINGS) is None


# ----------------------------------------------------------------------------- the decisions
def test_ordinary_production_raises_no_decision(tmp_path):
    result = build(tmp_path, fleet(over=-20))                                    # a little faster than theoretical, nothing odd
    assert rules.production_decisions(result, SETTINGS) == []


def test_theoretical_time_far_off_is_flagged_only_with_enough_runs(tmp_path):
    rows = fleet(over=-10) + [run("FAST", over=-250) for _ in range(40)] + [run("FEW", over=-250) for _ in range(5)]
    found = rules.rule_theoretical_time(build(tmp_path, rows), SETTINGS)
    assert found[0].count == 1 and found[0].examples[0].startswith("FAST: median run is 4.2 h faster") and "-42%" in found[0].examples[0]
    assert "FEW" not in found[0].title


def test_a_machine_slower_than_theoretical_is_flagged_too(tmp_path):
    found = rules.rule_theoretical_time(build(tmp_path, fleet(over=0) + [run("SLOW", over=200) for _ in range(40)]), SETTINGS)
    assert "slower" in found[0].examples[0]


def test_alarms_need_one_and_a_half_times_the_plant_average(tmp_path):
    rows = fleet(alarms=10) + [run("NOISY", alarms=40) for _ in range(40)] + [run("MILD", alarms=14) for _ in range(40)]
    found = rules.rule_alarms(build(tmp_path, rows), SETTINGS)
    assert "NOISY" in found[0].title and "MILD" not in found[0].title


def test_water_names_the_lighter_machine_that_stays_normal(tmp_path):
    rows = fleet(kg=100, water_per_kg=80) + [run("WET", kg=20, water_per_kg=300) for _ in range(40)] + [run("LIGHT", kg=5, water_per_kg=80) for _ in range(40)]
    found = rules.rule_water(build(tmp_path, rows), SETTINGS)
    assert "WET" in found[0].title and "LIGHT has lighter loads (5 kg) and uses 80 per kg" in found[0].examples[0]


def test_water_is_not_judged_with_fewer_than_three_machines(tmp_path):
    assert rules.rule_water(build(tmp_path, [run("A") for _ in range(40)] + [run("B", water_per_kg=900) for _ in range(40)]), SETTINGS) == []


def test_a_customer_with_a_high_redye_share_is_flagged(tmp_path):
    rows = fleet(n=60) + [run("MC01", customer="REDYER", redye=(i % 4 == 0)) for i in range(40)]
    found = rules.rule_redye_customers(build(tmp_path, rows), SETTINGS)
    assert "REDYER" in found[0].title and found[0].examples[0].startswith("REDYER: 25% of 40 runs")


def month_rows(shares):
    rows = []
    for index, share in enumerate(shares):
        start = dt.datetime(2026, 1 + index, 10, 8, 0)
        rows += [run("MC01", redye=(i < share * 100), start=start) for i in range(100)]
    return rows


def test_the_latest_month_is_compared_with_the_months_before_it(tmp_path):
    found = rules.rule_redye_month(build(tmp_path, month_rows([0.05, 0.05, 0.05, 0.05, 0.12])), SETTINGS)
    assert found and "2026-05" in found[0].title
    assert rules.rule_redye_month(build(tmp_path, month_rows([0.05, 0.05, 0.05, 0.05, 0.06])), SETTINGS) == []
    assert rules.rule_redye_month(build(tmp_path, month_rows([0.05, 0.05, 0.12])), SETTINGS) == []      # too few months to judge


def test_thin_months_are_not_compared(tmp_path):
    rows = month_rows([0.05, 0.05, 0.05, 0.05]) + [run("MC01", redye=True, start=dt.datetime(2026, 5, 3, 8, 0)) for _ in range(20)]
    assert rules.rule_redye_month(build(tmp_path, rows), SETTINGS) == []


def test_the_engine_adds_the_figures_and_the_decisions_to_the_report(tmp_path):
    from calculate.analysis.engine import run_analysis
    from calculate.analysis.inputs import ProgramState
    path = tmp_path / "PRODUZIONE.xlsx"
    pd.DataFrame([HEADER] + fleet(over=-10) + [run("FAST", over=-250) for _ in range(40)]).to_excel(path, header=False, index=False)
    report = run_analysis(ProgramState(paths={"produzione": str(path)}, ready={"produzione": True}), SETTINGS)
    assert report.insights is not None and "FAST" in report.insights.machines.index
    assert any(f.check == "decision.theoretical_time" for f in report.findings) and report.failures == []


def test_only_the_six_months_before_the_latest_are_the_baseline(tmp_path):
    # old months at 0% would make 11% look like a jump against the whole history, but it is normal for the last six months
    result = build(tmp_path, month_rows([0, 0, 0, 0, .10, .10, .10, .10, .10, .10, .11]))
    assert rules.rule_redye_month(result, SETTINGS) == []


def test_alarm_averages_skip_the_months_before_the_machines_logged_alarms(tmp_path):
    def start(month):
        return dt.datetime(2026, month, 10, 8, 0)
    rows = ([run("OLD", alarms=0, start=start(m)) for m in (1, 2) for _ in range(20)]       # not logged yet: reads 0
            + [run("OLD", alarms=10, start=start(m)) for m in (3, 4, 5) for _ in range(15)]
            + [run("NEW", alarms=10, start=start(m)) for m in (3, 4, 5) for _ in range(15)])
    result = build(tmp_path, rows)
    assert result.machines.loc["OLD", "alarms_per_run"] == 10 and result.machines.loc["NEW", "alarms_per_run"] == 10
    assert result.plant["alarms_per_run"] == 10 and result.alarms_recorded_from == "2026-03"
    assert pd.isna(result.months.loc["2026-01", "alarms_per_run"]) and result.months.loc["2026-04", "alarms_per_run"] == 10


def test_a_machine_with_a_high_redye_share_is_flagged(tmp_path):
    rows = fleet(n=60) + [run("BAD", redye=(i % 3 == 0)) for i in range(45)] + [run("TINY", redye=True) for _ in range(5)]
    found = rules.rule_redye_machines(build(tmp_path, rows), SETTINGS)
    assert len(found) == 1 and "BAD" in found[0].title and "TINY" not in found[0].title
    assert found[0].examples[0].startswith("BAD: 33.3% of 45 runs are re-dyes")



# ----------------------------------------------------------------------------- customers = the name before the first "-"
@pytest.mark.parametrize("cliente, customer", [
    ("MED-ETON AB", "MED"), ("MED-FAST TRACK", "MED"), ("EL KAMAL-LETTER 100", "EL KAMAL"), ("EL KAMAL-(LETTER 78)", "EL KAMAL"),
    ("EL KAMAL - LETTER 9", "EL KAMAL"), ("ELVY", "ELVY"), (" ICA ", "ICA"), ("-X", "-X"), ("A-B-C", "A")])
def test_a_customer_is_the_name_before_the_first_dash(cliente, customer):
    assert insights.customer_group(cliente) == customer


def test_the_names_of_one_customer_are_added_up_before_the_minimum_runs_is_applied(tmp_path):
    rows = ([run("MC01", customer="MED-ETON AB", redye=(i < 6)) for i in range(12)]
            + [run("MC01", customer="MED-FAST TRACK") for _ in range(12)] + [run("MC01", customer="MED") for _ in range(10)]
            + [run("MC01", customer="SMALL-A") for _ in range(5)])
    result = build(tmp_path, rows)
    assert list(result.customers.index) == ["MED"]                             # 34 runs together; SMALL has only 5
    assert result.customers.loc["MED", "runs"] == 34 and result.customers.loc["MED", "redye_share"] == pytest.approx(6 / 34)


def test_a_customer_written_in_two_cases_is_one_customer_spelled_the_usual_way(tmp_path):
    rows = [run("MC01", customer="MED-A") for _ in range(15)] + [run("MC01", customer="Med-B") for _ in range(6)] + [run("MC01", customer="MED") for _ in range(10)]
    assert list(build(tmp_path, rows).customers.index) == ["MED"]               # 31 runs together only if the cases are merged


def test_a_customer_split_into_small_names_is_flagged_when_the_whole_customer_re_dyes_a_lot(tmp_path):
    rows = (fleet(n=60) + [run("MC01", customer="REDYER-A", redye=True) for _ in range(20)]
            + [run("MC01", customer="REDYER-B", redye=True) for _ in range(20)])      # neither name has 30 runs on its own
    found = rules.rule_redye_customers(build(tmp_path, rows), SETTINGS)
    assert found and "REDYER" in found[0].title and found[0].examples[0].startswith("REDYER: 100% of 40 runs")


# ----------------------------------------------------------------------------- water per kg: only runs with both numbers
def test_runs_without_a_valid_weight_or_water_are_left_out_of_both_sides_of_the_ratio(tmp_path):
    rows = [run("MC01", kg=100, water_per_kg=80),                   # 8,000 water for 100 kg
            run("MC01", kg=100, water_per_kg=0),                    # a weight but no water: out of the denominator too
            run("MC01", kg=0, water_per_kg=80),                     # water but no weight: out of the numerator too
            run("MC01", kg=100, water_per_kg=80)]
    rows[2][HEADER.index("Consume acqua")] = 5000
    rows.append(run("MC01", kg=100, water_per_kg=80))
    rows[-1][HEADER.index("Consume acqua")] = None                  # water not written at all
    result = build(tmp_path, rows)
    assert result.machines.loc["MC01", "water_per_kg"] == pytest.approx(80)             # (8,000 + 8,000) / (100 + 100)
    assert result.machines.loc["MC01", "water_excluded"] == 3 and result.water_rows_excluded == 3
    assert result.plant["water_per_kg"] == pytest.approx(80)


def test_a_machine_with_no_valid_water_has_no_ratio_and_is_not_judged(tmp_path):
    rows = fleet(water_per_kg=80) + [run("DRY", water_per_kg=0) for _ in range(40)]
    result = build(tmp_path, rows)
    assert pd.isna(result.machines.loc["DRY", "water_per_kg"]) and result.machines.loc["DRY", "water_excluded"] == 40
    assert rules.rule_water(result, SETTINGS) == []


def test_the_water_decision_says_how_many_runs_were_left_out(tmp_path):
    rows = (fleet(kg=100, water_per_kg=80) + [run("WET", kg=20, water_per_kg=300) for _ in range(40)]
            + [run("LIGHT", kg=5, water_per_kg=80) for _ in range(40)] + [run("MC01", water_per_kg=0) for _ in range(3)])
    found = rules.rule_water(build(tmp_path, rows), SETTINGS)
    assert "3 runs without a valid weight or water consumption are left out of the water figures." in found[0].detail


# ----------------------------------------------------------------------------- the same figures month by month
def two_month_rows():
    jan, feb = dt.datetime(2026, 1, 10, 8, 0), dt.datetime(2026, 2, 10, 8, 0)
    return ([run("MC01", kg=100, customer="MED-A", start=jan, redye=(i < 2)) for i in range(10)]
            + [run("MC01", kg=200, customer="MED-B", start=feb) for _ in range(20)]
            + [run("MC02", kg=50, customer="ELVY", start=jan) for _ in range(5)]
            + [run("MC02", kg=70, customer="ELVY", start=feb) for _ in range(25)])


def test_every_machine_and_customer_has_its_figures_for_each_month_it_ran(tmp_path):
    result = build(tmp_path, two_month_rows())
    by_month = result.machines_by_month
    assert set(by_month.index) == {("2026-01", "MC01"), ("2026-01", "MC02"), ("2026-02", "MC01"), ("2026-02", "MC02")}
    assert by_month.loc[("2026-01", "MC01"), "runs"] == 10 and by_month.loc[("2026-01", "MC01"), "kg"] == 800
    assert by_month.loc[("2026-01", "MC01"), "redye_share"] == pytest.approx(0.2) and by_month.loc[("2026-02", "MC01"), "redye_share"] == 0
    assert by_month.loc[("2026-02", "MC02"), "avg_kg"] == 70
    customers = result.customers_by_month
    assert customers.loc[("2026-01", "MED"), "runs"] == 10 and customers.loc[("2026-02", "MED"), "runs"] == 20
    assert customers.loc[("2026-02", "ELVY"), "kg"] == 25 * 70


def test_the_monthly_figures_add_up_to_the_overall_figures(tmp_path):
    result = build(tmp_path, two_month_rows())
    sums = result.machines_by_month.groupby(level="machine")[["runs", "kg"]].sum()
    assert sums.loc["MC01", "runs"] == result.machines.loc["MC01", "runs"] == 30
    assert sums.loc["MC02", "kg"] == result.machines.loc["MC02", "kg"]
    assert result.customers_by_month.groupby(level="customer")["runs"].sum().to_dict() == result.customers["runs"].to_dict()


def test_a_customer_below_the_minimum_runs_overall_has_no_monthly_rows_and_a_month_without_a_run_has_none(tmp_path):
    rows = two_month_rows() + [run("MC01", customer="TINY", start=dt.datetime(2026, 1, 12, 8, 0)) for _ in range(3)]
    result = build(tmp_path, rows)
    assert "TINY" not in result.customers.index and "TINY" not in result.customers_by_month.index.get_level_values("customer")
    assert ("2026-01", "MED") in result.customers_by_month.index and ("2026-03", "MED") not in result.customers_by_month.index


def test_runs_without_a_start_are_in_the_overall_figures_but_in_no_month(tmp_path):
    rows = two_month_rows()
    rows.append(run("MC01", kg=999, customer="MED-A", start=dt.datetime(2026, 1, 11, 8, 0)))
    rows[-1][HEADER.index("Start")] = "not a date"
    result = build(tmp_path, rows)
    assert result.machines.loc["MC01", "runs"] == 31 and result.machines_by_month.loc[("2026-01", "MC01"), "runs"] == 10
