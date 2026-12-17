"""Decisions the production figures point to.

Each rule turns a number from ``insights.py`` into a finding that says what was measured, on how many runs, and
what to look at.  They are suggestions for the planner, not conclusions: the evidence lines carry the numbers
so the planner can judge them.
"""
from __future__ import annotations

import pandas as pd

from calculate.analysis.findings import Examples, Finding, Severity
from calculate.analysis.insights import ProductionInsights
from calculate.analysis.settings import AnalysisSettings

AREA = "Decisions"


def _basis(insights: ProductionInsights) -> str:
    notes = []
    if insights.runs_repaired:
        notes.append(f"{insights.runs_repaired:,} rows with misplaced cells were realigned first.")
    if insights.runs_time_rebuilt:
        notes.append(f"{insights.runs_time_rebuilt:,} empty Actual times were rebuilt as Theoric + Time Diff.")
    if insights.runs_excluded:
        notes.append(f"{insights.runs_excluded} rows that could not be realigned are left out.")
    return f"Based on {insights.runs_used:,} runs." + ("".join(" " + n for n in notes))


def _water_note(insights: ProductionInsights) -> str:
    excluded = insights.water_rows_excluded
    return (f" {excluded:,} run{'' if excluded == 1 else 's'} without a valid weight or water consumption "
            f"{'is' if excluded == 1 else 'are'} left out of the water figures.") if excluded else ""


def _hours(minutes: float) -> str:
    return f"{abs(minutes) / 60:.1f} h"


def rule_theoretical_time(insights: ProductionInsights, settings: AnalysisSettings) -> list[Finding]:
    machines = insights.machines
    if machines.empty:
        return []
    far = machines[(machines["runs_with_times"] >= settings.min_runs)
                   & (machines["over_pct"].abs() >= settings.theoretical_gap_pct)].sort_values("over_pct")
    if far.empty:
        return []
    lines = list(
        f"{name}: median run is {_hours(row.median_over_min)} {'faster' if row.median_over_min < 0 else 'slower'} "
        f"than the theoretical {_hours(row.median_theo_min)} ({row.over_pct:+.0f}%), {int(row.runs_with_times)} runs"
        for name, row in far.iterrows())
    items = [{"Machine": name, "Runs with times": int(row.runs_with_times), "Median theoretical (min)": round(row.median_theo_min),
              "Median vs theoretical (min)": round(row.median_over_min), "vs theoretical (%)": round(row.over_pct),
              "Suggested fix": "Recalibrate the theoretical time of the programs most used on this machine"} for name, row in far.iterrows()]
    return [Finding(
        check="decision.theoretical_time", area=AREA, severity=Severity.MEDIUM, source="produzione", count=len(far),
        title=f"Machines far from their theoretical time: {', '.join(far.index)}",
        detail=("The median real time of these machines differs from the theoretical time by "
                f"{settings.theoretical_gap_pct:.0f}% or more. Any schedule or machine-availability figure built on "
                "the theoretical time is off by about that much (booked too long where the machine is faster, "
                "too short where it is slower). " + _basis(insights)),
        action=("Compare the theoretical time of the programs most used on these machines with the real times and "
                "recalibrate them; if the machine really is that much faster, planning can book it for less time."),
        examples=Examples.of(lines, items),
    )]


def rule_alarms(insights: ProductionInsights, settings: AnalysisSettings) -> list[Finding]:
    machines, plant = insights.machines, insights.plant.get("alarms_per_run", float("nan"))
    if machines.empty or pd.isna(plant) or plant <= 0:
        return []
    high = machines[(machines["runs"] >= settings.min_runs)
                    & (machines["alarms_per_run"] > settings.alarms_factor * plant)].sort_values("alarms_per_run", ascending=False)
    if high.empty:
        return []
    return [Finding(
        check="decision.alarms", area=AREA, severity=Severity.LOW, source="produzione", count=len(high),
        title=f"Machines with far more alarms per run than the plant: {', '.join(high.index)}",
        detail=(f"The plant averages {plant:.1f} alarms per run; these machines are above {settings.alarms_factor:g} "
                "times that. Many alarms usually mean stops, operator calls and slower runs. Only the months in which the "
                "machines logged alarms are counted"
                + (f" (from {insights.alarms_recorded_from})" if insights.alarms_recorded_from else "") + ". " + _basis(insights)),
        action="Ask maintenance for the alarm list of these machines (the most frequent alarm is the first thing to fix).",
        examples=Examples.of(
            [f"{name}: {row.alarms_per_run:.1f} alarms per run over {int(row.runs)} runs ({row.alarms_per_run / plant:.1f}x the plant)"
             for name, row in high.iterrows()],
            [{"Machine": name, "Runs": int(row.runs), "Alarms per run": round(row.alarms_per_run, 1), "Plant average": round(plant, 1),
              "Times the plant": round(row.alarms_per_run / plant, 1),
              "Suggested fix": "Ask maintenance for the alarm list of this machine"} for name, row in high.iterrows()]),
    )]


def _water_line(name, row, machines, high_names, judged_names) -> str:
    line = f"{name}: {row.water_per_kg:.0f} per kg, average load {row.avg_kg:.0f} kg per run, {int(row.runs)} runs"
    lighter = machines.loc[[m for m in judged_names if m not in high_names]]
    lighter = lighter[lighter["avg_kg"] < row.avg_kg].sort_values("avg_kg")
    if not lighter.empty:
        control = lighter.iloc[0]
        line += f"; {lighter.index[0]} has lighter loads ({control.avg_kg:.0f} kg) and uses {control.water_per_kg:.0f} per kg"
    return line


def rule_water(insights: ProductionInsights, settings: AnalysisSettings) -> list[Finding]:
    machines = insights.machines
    judged = machines[machines["runs"] >= settings.min_runs]["water_per_kg"].dropna()
    if len(judged) < 3:
        return []
    median = float(judged.median())
    high = machines.loc[judged[judged > settings.water_factor * median].index].sort_values("water_per_kg", ascending=False)
    if high.empty:
        return []
    return [Finding(
        check="decision.water", area=AREA, severity=Severity.MEDIUM, source="produzione", count=len(high),
        title=f"Machines using far more water per kg than the others: {', '.join(high.index)}",
        detail=(f"The median machine uses {median:.0f} per kg (the unit of the report's Consume acqua column); these use "
                f"more than {settings.water_factor:g} times that. Light loads raise water per kg, so the average load "
                "per run is shown; if other machines with lighter loads stay normal, the cause is the machine. "
                + _basis(insights) + _water_note(insights)),
        action="Check the water meter and the bath ratio (Bagno Pieno / Bagno ridotto) of these machines.",
        examples=Examples.of(
            [_water_line(name, row, machines, high.index, judged.index) for name, row in high.iterrows()],
            [{"Machine": name, "Runs": int(row.runs), "Average load (kg)": round(row.avg_kg), "Water per kg": round(row.water_per_kg),
              "Median machine": round(median), "Suggested fix": "Check the water meter and the bath ratio of this machine"}
             for name, row in high.iterrows()]),
    )]


def rule_redye_customers(insights: ProductionInsights, settings: AnalysisSettings) -> list[Finding]:
    customers, plant = insights.customers, insights.plant.get("redye_share", float("nan"))
    if customers.empty or pd.isna(plant):
        return []
    limit = max(settings.redye_factor * plant, plant + settings.redye_min_points)
    high = customers[customers["redye_share"] >= limit]
    if high.empty:
        return []
    return [Finding(
        check="decision.redye_customers", area=AREA, severity=Severity.MEDIUM, source="produzione", count=len(high),
        title=f"Customers with a much higher re-dye share than the plant ({plant:.1%}): {', '.join(high.head(4).index)}",
        detail=("A re-dye is a run with an Ordine starting with L, a Codice ending in RI / AR / AY, a Ritintura / Ritinto process or a "
                "Rilavorazione flag (blind baths T.C are not counted). For these customers it happens at least "
                f"{limit:.0%} of the time, over {settings.min_runs}+ runs, so it is likely tied to their shades, "
                "articles or approval rules rather than chance. " + _basis(insights)),
        action=("Look at the Partite behind the re-dyes of these customers: the same colour, article or quality reason "
                "repeating points to a recipe or an approval rule to fix once."),
        examples=Examples.of(
            [f"{name}: {row.redye_share:.0%} of {int(row.runs)} runs are re-dyes ({row.kg:,.0f} kg)" for name, row in high.iterrows()],
            [{"Customer": name, "Runs": int(row.runs), "Kg": round(row.kg), "Re-dye share": f"{row.redye_share:.1%}",
              "Plant share": f"{plant:.1%}",
              "Suggested fix": "Look at the re-dyed Partite of this customer: the same shade, article or approval reason repeating"}
             for name, row in high.iterrows()]),
    )]


def rule_redye_machines(insights: ProductionInsights, settings: AnalysisSettings) -> list[Finding]:
    machines, plant = insights.machines, insights.plant.get("redye_share", float("nan"))
    if machines.empty or pd.isna(plant):
        return []
    limit = max(settings.redye_factor * plant, plant + settings.redye_min_points)
    high = machines[(machines["runs"] >= settings.min_runs) & (machines["redye_share"] >= limit)].sort_values(
        "redye_share", ascending=False)
    if high.empty:
        return []
    return [Finding(
        check="decision.redye_machines", area=AREA, severity=Severity.MEDIUM, source="produzione", count=len(high),
        title=f"Machines with a much higher re-dye share than the plant ({plant:.1%}): {', '.join(high.index)}",
        detail=("A re-dye costs a second run of dyes, chemicals, water and machine time. These machines re-dye at least "
                f"{limit:.0%} of their runs, which points at the machine (temperature, dosing, level control) or at the work "
                "given to it (the shades or articles sent there). " + _basis(insights)),
        action="Compare the re-dyed Partite of these machines with the same shades on other machines before blaming the recipe.",
        examples=Examples.of(
            [f"{name}: {row.redye_share:.1%} of {int(row.runs)} runs are re-dyes (plant {plant:.1%})" for name, row in high.iterrows()],
            [{"Machine": name, "Runs": int(row.runs), "Re-dye share": f"{row.redye_share:.1%}", "Plant share": f"{plant:.1%}",
              "Suggested fix": "Compare this machine's re-dyed Partite with the same shades on other machines"}
             for name, row in high.iterrows()]),
    )]


def rule_redye_month(insights: ProductionInsights, settings: AnalysisSettings) -> list[Finding]:
    months = insights.months
    if months.empty:
        return []
    thick = months[months["runs"] >= settings.month_min_runs]
    if len(thick) < 4:
        return []
    last, earlier = thick.iloc[-1], thick.iloc[:-1].tail(6)
    baseline = float(earlier["redye_share"].mean())
    share = float(last["redye_share"])
    if share < settings.month_redye_factor * baseline or share < baseline + settings.month_redye_points:
        return []
    return [Finding(
        check="decision.redye_month", area=AREA, severity=Severity.LOW, source="produzione", count=1,
        title=f"Re-dye share in {thick.index[-1]} is {share:.1%}, above the {baseline:.1%} of the earlier months",
        detail=(f"Compared with the average of the {len(earlier)} months before it that have {settings.month_min_runs}+ runs. "
                "One high month can be chance; two in a row is a trend. " + _basis(insights)),
        action="Check what changed that month (a new customer or article, a machine, a batch of yarn) before it repeats.",
        examples=Examples.of(
            [f"{name}: {row.redye_share:.1%} of {int(row.runs)} runs" for name, row in thick.tail(4).iterrows()],
            [{"Month": name, "Runs": int(row.runs), "Re-dye share": f"{row.redye_share:.1%}",
              "Suggested fix": "Check what changed that month" if name == thick.index[-1] else ""} for name, row in thick.iterrows()],
            limit=10),
    )]


RULES = (rule_theoretical_time, rule_alarms, rule_water, rule_redye_customers, rule_redye_machines, rule_redye_month)


def production_decisions(insights: ProductionInsights, settings: AnalysisSettings) -> list[Finding]:
    found: list[Finding] = []
    for rule in RULES:
        found.extend(rule(insights, settings))
    return found
