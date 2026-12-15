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
    redye_signals: dict[str, int] = field(default_factory=dict)   # how many runs each re-dye signal marks
    alarms_recorded_from: str | None = None   # first month in which the machines logged alarms (earlier months read 0)
    plant: dict[str, float] = field(default_factory=dict)
    machines: pd.DataFrame = field(default_factory=pd.DataFrame)
    months: pd.DataFrame = field(default_factory=pd.DataFrame)
    customers: pd.DataFrame = field(default_factory=pd.DataFrame)
    customer_monthly: pd.DataFrame = field(default_factory=pd.DataFrame)
    machine_monthly: pd.DataFrame = field(default_factory=pd.DataFrame)
    customers_all: pd.DataFrame = field(default_factory=pd.DataFrame)


def _numeric(table: RawTable, frame: pd.DataFrame, name: str) -> pd.Series | None:
    column = table.column(name)
    return to_numbers(frame[column]) if column else None


def customer_group(name: str) -> str:
    """Map a production Cliente label to one stable customer name.

    Known customer labels may contain an extra prefix/suffix, spelling
    separators, parentheses, or project codes.  Known names therefore win
    over the generic "text before the first dash" rule.
    """
    text = str(name).strip()
    if not text:
        return text

    canonical = {
        "ELVY": "ELVY",
        "SHARABATI": "SHARABATI",
        "EL KAMAL": "EL KAMAL",
        "MED": "MED",
        "ICA": "ICA",
        "ENVA": "ENVA",
        "NAGA": "NAGA",
        "NAGATEX": "NAGA",
        "ALBINI": "MED",
    }
    compact = " ".join(text.upper().replace("_", " ").replace("/", " ").replace("-", " ")
                      .replace("(", " ").replace(")", " ").split())

    # AL-KAMAL / AL KAMAL / ELKAMAL are common spellings of EL KAMAL.
    if "KAMAL" in compact:
        return "EL KAMAL"

    compact_tokens = set(compact.split())
    for canonical_name in ("SHARABATI", "ELVY", "ENVA", "NAGATEX", "NAGA", "ICA", "MED", "ALBINI"):
        if canonical_name in compact_tokens:
            return canonical[canonical_name]

    head = text.split("-", 1)[0].strip()
    if not head:
        return text

    # Parenthesized/project suffixes on an unknown customer belong to the
    # same generic customer label; keep the existing dash behavior for
    # backward compatibility.
    head = head.split("(", 1)[0].strip()
    return head if head else text


def _customers(names: pd.Series) -> pd.Series:
    """Cliente cells as customers: grouped by the name before "-", spelled the way it is written most often."""
    grouped = names.map(customer_group)
    key = grouped.str.casefold()
    spelling = grouped.groupby(key).agg(lambda spellings: spellings.value_counts().index[0])
    return key.map(spelling).where(grouped != "", "")


def build_production_insights(table: RawTable, settings: AnalysisSettings) -> ProductionInsights | None:
    frame = table.frame
    machine_col, weight_col = table.column("Machine Name"), table.column("Peso")
    if machine_col is None or weight_col is None:
        return None
    repaired = layout_repair.repair_frame(frame)
    if repaired is not None:
        frame, kinds = repaired
        unusable = kinds == layout_repair.UNREPAIRABLE
        runs_repaired = int((kinds.isin([layout_repair.LEFT_SHIFT, layout_repair.EXTRA_CELLS])).sum())
    else:                                         # a table without the columns the repair needs: leave shifted rows out
        unusable = shifted_production_rows(frame)
        unusable = unusable if unusable is not None else pd.Series(False, index=frame.index)
        runs_repaired = 0
    used = frame[~unusable]
    if used.empty:
        return None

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
    data["over"] = data["act"] - data["theo"]
    for key, name in (("alarms", "Alarms #"), ("manual", "Manual Op.s #"), ("water", "Consume acqua")):
        values = _numeric(table, used, name)
        data[key] = values if values is not None else float("nan")
    process_col, rework_col = table.column("Process type"), table.column("Rilavorazione")
    order_col, code_col = table.column("Ordine"), table.column("Codice")
    empty = pd.Series("", index=used.index)
    order = to_text(used[order_col]).str.upper() if order_col else empty
    code = to_text(used[code_col]).str.upper().str.rstrip() if code_col else empty
    signals = {
        "Ordine starts with L": order.str.startswith("L"),
        "Codice ends in " + "/".join(settings.redye_codice_suffixes): code.str.endswith(tuple(settings.redye_codice_suffixes)),
        "Process type Ritintura / Ritinto": (to_text(used[process_col]).str.casefold().str.startswith("ritint")
                                             if process_col else pd.Series(False, index=used.index)),
        "Rilavorazione flag": (to_numbers(used[rework_col]).fillna(0) > 0 if rework_col else pd.Series(False, index=used.index)),
    }
    blind = code.str.endswith(settings.blind_bath_suffix.upper()) if code_col else pd.Series(False, index=used.index)
    redye = pd.Series(False, index=used.index)
    for signal in signals.values():
        redye |= signal
    data["redye"] = redye.astype(float).where(~blind)         # a blind bath is neither a re-dye nor a production run
    data["blind"] = blind
    customer_col = table.column("Cliente")
    data["customer"] = _customers(to_text(used[customer_col])) if customer_col else ""
    data = data[data["machine"] != ""]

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
        runs_total=len(frame), runs_used=len(data), runs_excluded=int(unusable.sum()), runs_repaired=runs_repaired,
        runs_with_times=int(data["over"].notna().sum()), runs_time_rebuilt=int((data["rebuilt"] & data["over"].notna()).sum()),
        runs_blind_bath=int(data["blind"].sum()),
        redye_signals={name: int((signal & ~blind).loc[data.index].sum()) for name, signal in signals.items()},
        alarms_recorded_from=str(alarms_from) if alarms_from is not None else None,
    )
    result.plant = {
        "median_over_min": float(data["over"].median()) if data["over"].notna().any() else float("nan"),
        "alarms_per_run": float(data["alarms_logged"].mean()),
        "manual_per_run": float(data["manual_logged"].mean()),
        "redye_share": float(data["redye"].mean()),
        "water_per_kg": float(data["water"].sum() / data["kg"].sum()) if data["kg"].sum() else float("nan"),
    }

    by_machine = data.groupby("machine")
    machines = pd.DataFrame({
        "runs": by_machine.size(),
        "kg": by_machine["kg"].sum(),
        "avg_kg": by_machine["kg"].mean(),
        "runs_with_times": by_machine["over"].count(),
        "median_over_min": by_machine["over"].median(),
        "median_theo_min": by_machine["theo"].median(),
        "alarms_per_run": by_machine["alarms_logged"].mean(),
        "manual_per_run": by_machine["manual_logged"].mean(),
        "redye_share": by_machine["redye"].mean(),
    })
    machines["over_pct"] = machines["median_over_min"] / machines["median_theo_min"] * 100
    machines["water_per_kg"] = by_machine["water"].sum() / by_machine["kg"].sum()
    result.machines = machines.sort_index()

    if data["start"].notna().any():
        month = data["start"].dt.to_period("M")
        by_month = data.groupby(month)
        months = pd.DataFrame({
            "runs": by_month.size(), "kg": by_month["kg"].sum(),
            "redye_share": by_month["redye"].mean(), "alarms_per_run": by_month["alarms_logged"].mean(),
            "median_over_min": by_month["over"].median(),
        })
        months.index = months.index.astype(str)
        result.months = months.sort_index()

        # Month-specific views deliberately keep the full Period x entity
        # universe.  The UI uses these frames and fills absent combinations
        # with zero, without changing the production calculations above.
        by_month_machine = data.groupby([month, "machine"], dropna=False)
        result.machine_monthly = pd.DataFrame({
            "runs": by_month_machine.size(),
            "kg": by_month_machine["kg"].sum(),
            "redye_share": by_month_machine["redye"].mean(),
            "median_over_min": by_month_machine["over"].median(),
            "median_theo_min": by_month_machine["theo"].median(),
        })
        result.machine_monthly["over_pct"] = (
            result.machine_monthly["median_over_min"] / result.machine_monthly["median_theo_min"] * 100
        )
        result.machine_monthly.index = pd.MultiIndex.from_tuples(
            [(str(month), entity) for month, entity in result.machine_monthly.index],
            names=("month", "machine"),
        )

    named = data[data["customer"] != ""]
    if not named.empty:
        by_customer = named.groupby("customer")
        customers = pd.DataFrame({"runs": by_customer.size(), "kg": by_customer["kg"].sum(),
                                  "redye_share": by_customer["redye"].mean()})
        result.customers_all = customers.sort_index()
        result.customers = customers[customers["runs"] >= settings.min_runs].sort_values(
            ["redye_share", "runs"], ascending=False)
        by_month_customer = named.groupby([named["start"].dt.to_period("M"), "customer"], dropna=False)
        result.customer_monthly = pd.DataFrame({
            "runs": by_month_customer.size(),
            "kg": by_month_customer["kg"].sum(),
            "redye_share": by_month_customer["redye"].mean(),
        })
        result.customer_monthly.index = pd.MultiIndex.from_tuples(
            [(str(month), entity) for month, entity in result.customer_monthly.index],
            names=("month", "customer"),
        )
    return result
