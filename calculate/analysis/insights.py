"""Production figures from the PRODUZIONE report: per machine, per month, per customer (the name before the first "-").

Rows whose cells are out of place are put back first (``layout_repair``), so the figures are the same whether
the file was fixed or not; a row that cannot be repaired is left out and counted in ``runs_excluded``.
Durations come from ``Actual time`` minus ``Theoric Time`` (the report's own ``Time Diff.`` is the same
figure); where ``Actual time`` is empty it is rebuilt as ``Theoric Time`` + ``Time Diff.`` (it matches End - Start as
often as the real one does) and the number of such runs is reported in ``runs_time_rebuilt``.

A re-dye is recognised by any of: Ordine starting with L (a re-dye with its own Dispo and Partita), a Codice ending in
RI / AR / AY (a re-dye without a new Dispo), a Ritintura / Ritinto Process type, or a Rilavorazione flag.  A Codice
ending in T.C is a blind bath: it is neither production nor a re-dye and is left out of the re-dye shares.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re

import pandas as pd

from calculate.analysis import layout_repair
from calculate.analysis.checks_files import shifted_production_rows
from calculate.analysis.readers import RawTable, to_dates, to_numbers, to_seconds, to_text
from calculate.analysis.settings import AnalysisSettings


@dataclass
class ProductionInsights:
    first_start: pd.Timestamp | None = None
    last_start: pd.Timestamp | None = None
    runs_total: int = 0
    runs_used: int = 0
    runs_excluded: int = 0          # rows out of place that could not be repaired
    runs_repaired: int = 0          # rows whose cells were put back in place before the figures were taken
    runs_with_times: int = 0        # runs that have both a theoretical and an actual time
    runs_time_rebuilt: int = 0      # ... of which the actual time was rebuilt as Theoric Time + Time Diff.
    runs_blind_bath: int = 0
    redye_kg_excluded: float = 0.0
    water_rows_excluded: int = 0    # runs with no valid weight or no valid water consumption: left out of Water / kg
    water_rows_imputed: int = 0     # zero Consume acqua cells filled with the machine/Codice median
    redye_signals: dict[str, int] = field(default_factory=dict)   # how many runs each re-dye signal marks
    # every re-dye rule on its own: (key, label, runs it marks, switched on)
    redye_rules: list[tuple[str, str, int, bool]] = field(default_factory=list)
    runs: pd.DataFrame | None = None   # the per-run frame, kept so the page can recompute with other rules
    alarms_recorded_from: str | None = None   # first month in which the machines logged alarms (earlier months read 0)
    plant: dict[str, float] = field(default_factory=dict)
    machines: pd.DataFrame = field(default_factory=pd.DataFrame)
    months: pd.DataFrame = field(default_factory=pd.DataFrame)
    customers: pd.DataFrame = field(default_factory=pd.DataFrame)
    customers_all: pd.DataFrame = field(default_factory=pd.DataFrame)
    # the same figures for each month: index (month 'YYYY-MM', machine / customer); a machine or customer that did not run in a month has no row
    machines_by_month: pd.DataFrame = field(default_factory=pd.DataFrame)
    machine_monthly: pd.DataFrame = field(default_factory=pd.DataFrame)
    customers_by_month: pd.DataFrame = field(default_factory=pd.DataFrame)
    customer_monthly: pd.DataFrame = field(default_factory=pd.DataFrame)


def _numeric(table: RawTable, frame: pd.DataFrame, name: str) -> pd.Series | None:
    column = table.column(name)
    return to_numbers(frame[column]) if column else None


def customer_group(name: str) -> str:
    """Map a production Cliente label to one stable customer name."""
    text = str(name).strip()
    if not text:
        return text

    canonical = {
        "ELVY": "ELVY",
        "ELV": "ELVY",
        "SHARABATI": "SHARABATI",
        "SHARBATI": "SHARABATI",
        "EL KAMAL": "EL KAMAL",
        "MED": "MED",
        "ICA": "ICA",
        "ENVA": "ENVA",
        "NAGA": "NAGA",
        "NAGATEX": "NAGA",
        "ALBINI": "MED",
    }
    compact = " ".join(
        text.upper().replace("_", " ").replace("/", " ").replace("-", " ")
        .replace("(", " ").replace(")", " ").split()
    )
    compact_key = re.sub(r"[^A-Z0-9]", "", compact)
    if "KAMAL" in compact_key:
        return "EL KAMAL"
    if "SHARAB" in compact_key or "SHARBAT" in compact_key:
        return "SHARABATI"
    if "NAGA" in compact_key:
        return "NAGA"
    # MED and ICA are matched as whole words: as substrings they would also catch AHMED or AMERICA.
    words = compact.split()
    if "ALBINI" in compact_key or any(re.fullmatch(r"MED\d*", word) for word in words):
        return "MED"
    if "ELV" in compact_key:
        return "ELVY"
    if "ENVA" in compact_key:
        return "ENVA"
    if any(re.fullmatch(r"ICA\d*", word) for word in words):
        return "ICA"
    compact_tokens = set(compact.split())
    for canonical_name in ("SHARABATI", "SHARBATI", "ELVY", "ELV", "ENVA", "NAGATEX", "NAGA", "ICA", "MED", "ALBINI"):
        if canonical_name in compact_tokens:
            return canonical[canonical_name]

    head = text.split("-", 1)[0].strip()
    if not head:
        return text
    head = head.split("(", 1)[0].strip()
    return head if head else text


def _customers(names: pd.Series) -> pd.Series:
    """Cliente cells grouped by customer_group's canonical names."""
    grouped = names.map(customer_group)
    key = grouped.str.casefold()
    spelling = grouped.groupby(key).agg(lambda spellings: spellings.value_counts().index[0])
    return key.map(spelling).where(grouped != "", "")


def _machine_stats(by) -> pd.DataFrame:
    """The machine figures of one group of runs (a machine overall, or a machine in a month)."""
    stats = pd.DataFrame({
        "runs": by.size(),
        "kg": by["production_kg"].sum(),
        "avg_kg": by["production_kg"].mean(),
        "runs_with_times": by["over"].count(),
        "median_over_min": by["over"].median(),
        "median_theo_min": by["theo"].median(),
        "alarms_per_run": by["alarms_logged"].mean(),
        "manual_per_run": by["manual_logged"].mean(),
        "redye_share": by["redye"].mean(),
    })
    stats["over_pct"] = stats["median_over_min"] / stats["median_theo_min"] * 100
    stats["water_per_kg"] = by["production_water_ok"].sum() / by["production_kg_water"].sum()
    stats["consume_acqua"] = by["production_consume_acqua"].sum(min_count=1)
    stats["water_excluded"] = by["water_bad"].sum()
    return stats


def _customer_stats(by) -> pd.DataFrame:
    stats = pd.DataFrame({"runs": by.size(), "kg": by["production_kg"].sum(), "redye_share": by["redye"].mean(),
                          "consume_acqua": by["production_consume_acqua"].sum(min_count=1)})
    stats["water_per_kg"] = by["production_water_ok"].sum() / by["production_kg_water"].sum()
    return stats


# The per-run columns of the "produzione_analysis" snapshot (see production_store): everything the figures need, taken
# after the layout repair.  The re-dye signals are NOT stored as results: the raw Ordine / Codice / Process type /
# Rilavorazione are, so a change in the settings (suffix list) applies to a stored snapshot as well.
RUN_COLUMNS = ("machine", "kg", "start", "theo", "act", "rebuilt", "alarms", "manual", "water",
               "ordine", "codice", "process", "rework", "cliente", "unusable", "repaired")


def prepare_runs(table: RawTable) -> pd.DataFrame | None:
    """One row per PRODUZIONE row (after the layout repair) with the columns in ``RUN_COLUMNS``; None when the table
    has no Machine Name / Peso column.  Rows that cannot be repaired stay in with ``unusable`` set."""
    frame = table.frame
    machine_col, weight_col = table.column("Machine Name"), table.column("Peso")
    if machine_col is None or weight_col is None:
        return None
    repaired = layout_repair.repair_frame(frame)
    if repaired is not None:
        frame, kinds = repaired
        unusable = kinds == layout_repair.UNREPAIRABLE
        fixed = kinds.isin([layout_repair.LEFT_SHIFT, layout_repair.EXTRA_CELLS])
    else:                                         # a table without the columns the repair needs: leave shifted rows out
        unusable = shifted_production_rows(frame)
        unusable = unusable if unusable is not None else pd.Series(False, index=frame.index)
        fixed = pd.Series(False, index=frame.index)
    used = frame[~unusable]

    data = pd.DataFrame(index=used.index)
    data["machine"] = to_text(used[machine_col])
    data["kg"] = to_numbers(used[weight_col])
    start_col = table.column("Start")
    data["start"] = to_dates(used[start_col]) if start_col else pd.NaT
    theo_col, act_col, diff_col = table.column("Theoric Time"), table.column("Actual time"), table.column("Time Diff.")
    data["rebuilt"] = False
    if theo_col and act_col:
        theo, act = to_seconds(used[theo_col]) / 60, to_seconds(used[act_col]) / 60
        if diff_col:
            rebuilt = act.isna() & to_seconds(used[diff_col]).notna() & theo.notna()
            act = act.where(~rebuilt, theo + to_seconds(used[diff_col]) / 60)
            data["rebuilt"] = rebuilt
        valid = (theo > 0) & (act > 0)
        data["theo"], data["act"] = theo.where(valid), act.where(valid)
    else:
        data["theo"] = data["act"] = float("nan")
    for key, name in (("alarms", "Alarms #"), ("manual", "Manual Op.s #"), ("water", "Consume acqua")):
        values = _numeric(table, used, name)
        data[key] = values if values is not None else float("nan")
    process_col, rework_col = table.column("Process type"), table.column("Rilavorazione")
    order_col, code_col, customer_col = table.column("Ordine"), table.column("Codice"), table.column("Cliente")
    empty = pd.Series("", index=used.index)
    data["ordine"] = to_text(used[order_col]).str.upper() if order_col else empty
    data["codice"] = to_text(used[code_col]).str.upper().str.rstrip() if code_col else empty
    data["process"] = to_text(used[process_col]) if process_col else empty
    data["rework"] = to_numbers(used[rework_col]) if rework_col else float("nan")
    data["cliente"] = to_text(used[customer_col]) if customer_col else empty

    runs = data.reindex(frame.index)               # the rows left out come back as empty rows, flagged below
    runs["rebuilt"] = runs["rebuilt"] == True  # noqa: E712 -- rows left out read NaN: not rebuilt
    for column in ("machine", "ordine", "codice", "process", "cliente"):
        runs[column] = runs[column].fillna("")
    runs["unusable"] = unusable.astype(bool)
    runs["repaired"] = fixed.astype(bool)
    return runs[list(RUN_COLUMNS)].reset_index(drop=True)


def build_production_insights(table: RawTable, settings: AnalysisSettings) -> ProductionInsights | None:
    runs = prepare_runs(table)
    return insights_from_runs(runs, settings) if runs is not None else None


def _redye_rules(used: pd.DataFrame, order: pd.Series, code: pd.Series,
                 settings: AnalysisSettings) -> dict[str, tuple[str, pd.Series]]:
    """key -> (label, which runs it marks) for every rule that makes a run a re-dye."""
    rules = {"order_l": ("Ordine starts with L (official re-dye, own Dispo)", order.str.startswith("L"))}
    for suffix in settings.redye_codice_suffixes:
        rules[f"codice:{suffix}"] = (f"Codice ends in {suffix}", code.str.endswith(suffix))
    rules["process"] = ("Process type Ritintura / Ritinto",
                        used["process"].fillna("").astype(str).str.casefold().str.startswith("ritint"))
    rules["rework"] = ("Rilavorazione flag", pd.to_numeric(used["rework"], errors="coerce").fillna(0) > 0)
    return rules


def insights_from_runs(runs: pd.DataFrame, settings: AnalysisSettings) -> ProductionInsights | None:
    """The production figures from the per-run frame of ``prepare_runs`` (read from the file or from SQLite)."""
    unusable = runs["unusable"].astype(bool)
    runs_repaired = int(runs["repaired"].astype(bool).sum())
    used = runs[~unusable]
    if used.empty:
        return None

    data = pd.DataFrame(index=used.index)
    for column in ("machine", "kg", "start", "theo", "act", "rebuilt", "alarms", "manual", "water"):
        data[column] = used[column]
    data["start"] = pd.to_datetime(data["start"])
    data["rebuilt"] = data["rebuilt"].astype(bool)
    data["over"] = data["act"] - data["theo"]
    order, code = used["ordine"].fillna("").astype(str), used["codice"].fillna("").astype(str)
    rules = _redye_rules(used, order, code, settings)
    off = set(settings.redye_disabled_rules)
    suffixes = [s for s in settings.redye_codice_suffixes if f"codice:{s}" not in off]
    signals = {}
    if "order_l" not in off:
        signals["Ordine starts with L"] = rules["order_l"][1]
    if suffixes:
        signals["Codice ends in " + "/".join(suffixes)] = code.str.endswith(tuple(suffixes))
    for key in ("process", "rework"):
        if key not in off:
            signals[rules[key][0]] = rules[key][1]
    blind = code.str.endswith(settings.blind_bath_suffix.upper())
    redye = pd.Series(False, index=used.index)
    for signal in signals.values():
        redye |= signal
    # Water per kg needs both numbers: a run with a weight but no water (or water but no weight) is left out of the
    # numerator AND the denominator, or the ratio is skewed by whichever half is missing.
    valid_water = (data["kg"] > 0) & (data["water"] > 0)
    data["water_bad"] = ~valid_water
    data["water_ok"] = data["water"].where(valid_water)
    data["kg_water"] = data["kg"].where(valid_water)
    data["redye"] = redye.astype(float).where(~blind)         # a blind bath is neither a re-dye nor a production run
    data["blind"] = blind
    data["customer"] = _customers(used["cliente"].fillna("").astype(str)) if (used["cliente"] != "").any() else ""
    data = data[data["machine"] != ""]
    data["consume_acqua"] = data["water"]
    code = used["codice"].reindex(data.index).fillna("").astype(str).str.strip().str.upper()
    water_median = data["consume_acqua"].where(data["consume_acqua"] > 0).groupby(
        [data["machine"], code]
    ).transform("median")
    zero_water = data["consume_acqua"].eq(0) & code.ne("")
    water_imputed = zero_water & water_median.notna()
    data.loc[water_imputed, "consume_acqua"] = water_median.loc[water_imputed]
    data["production"] = (~data["redye"].fillna(False).astype(bool)) & (~data["blind"].astype(bool))
    data["production_kg"] = data["kg"].where(data["production"])
    data["production_water_ok"] = data["water_ok"].where(data["production"])
    data["production_kg_water"] = data["kg_water"].where(data["production"])
    data["production_consume_acqua"] = data["consume_acqua"].where(data["production"])

    # The machines' alarm and manual-operation counters read 0 in the months before they were logged; averaging those
    # zeros in would make a machine look calmer the longer it has run.  A month counts as logged when most of its
    # runs show an alarm; the two counters are only averaged over logged months.
    month_of = data["start"].dt.to_period("M") if data["start"].notna().any() else pd.Series(pd.NaT, index=data.index)
    logged_share = (data["alarms"] > 0).groupby(month_of).mean()
    logged_months = set(logged_share[logged_share >= 0.5].index)
    data["logged"] = month_of.isin(logged_months)
    for key in ("alarms", "manual"):
        data[key + "_logged"] = data[key].where(data["logged"])
    first_month = month_of.min() if month_of.notna().any() else None
    alarms_from = min(logged_months) if logged_months and first_month is not None and min(logged_months) > first_month else None

    result = ProductionInsights(
        first_start=data["start"].min() if data["start"].notna().any() else None,
        last_start=data["start"].max() if data["start"].notna().any() else None,
        runs_total=len(runs), runs_used=len(data), runs_excluded=int(unusable.sum()), runs_repaired=runs_repaired,
        runs_with_times=int(data["over"].notna().sum()), runs_time_rebuilt=int((data["rebuilt"] & data["over"].notna()).sum()),
        runs_blind_bath=int(data["blind"].sum()), water_rows_excluded=int((~valid_water).sum()),
        water_rows_imputed=int(water_imputed.sum()),
        redye_kg_excluded=float(data.loc[data["redye"].fillna(False).astype(bool), "kg"].sum()),
        redye_signals={name: int((signal & ~blind).loc[data.index].sum()) for name, signal in signals.items()},
        redye_rules=[(key, label, int((mask & ~blind).loc[data.index].sum()), key not in off)
                     for key, (label, mask) in rules.items()],
        runs=runs,
        alarms_recorded_from=str(alarms_from) if alarms_from is not None else None,
    )
    result.plant = {
        "kg": float(data["production_kg"].sum()),
        "median_over_min": float(data["over"].median()) if data["over"].notna().any() else float("nan"),
        "alarms_per_run": float(data["alarms_logged"].mean()),
        "manual_per_run": float(data["manual_logged"].mean()),
        "redye_share": float(data["redye"].mean()),
        "water_per_kg": float(data["water_ok"].sum() / data["kg_water"].sum()) if data["kg_water"].sum() else float("nan"),
        "consume_acqua": float(data["consume_acqua"].sum(min_count=1)),
    }

    result.machines = _machine_stats(data.groupby("machine")).sort_index()
    data["month"] = data["start"].dt.to_period("M").astype(str).where(data["start"].notna(), "")
    dated = data[data["month"] != ""]
    if not dated.empty:
        result.machines_by_month = _machine_stats(dated.groupby(["month", "machine"])).sort_index()
        result.machine_monthly = result.machines_by_month

    if data["start"].notna().any():
        month = data["start"].dt.to_period("M")
        by_month = data.groupby(month)
        months = pd.DataFrame({
            "runs": by_month.size(), "kg": by_month["production_kg"].sum(),
            "redye_share": by_month["redye"].mean(), "alarms_per_run": by_month["alarms_logged"].mean(),
            "median_over_min": by_month["over"].median(),
        })
        months["water_per_kg"] = by_month["production_water_ok"].sum() / by_month["production_kg_water"].sum()
        months["consume_acqua"] = by_month["production_consume_acqua"].sum(min_count=1)
        months.index = months.index.astype(str)
        result.months = months.sort_index()

    named = data[data["customer"] != ""]
    if not named.empty:
        customers = _customer_stats(named.groupby("customer"))
        result.customers_all = customers.sort_values(["redye_share", "runs"], ascending=False)
        result.customers = customers[customers["runs"] >= settings.min_runs].sort_values(
            ["redye_share", "runs"], ascending=False)
        monthly = dated[dated["customer"] != ""]
        if not monthly.empty:
            result.customer_monthly = _customer_stats(monthly.groupby(["month", "customer"])).sort_index()
            result.customers_by_month = result.customer_monthly[
                result.customer_monthly.index.get_level_values("customer").isin(result.customers.index)
            ]
    return result
