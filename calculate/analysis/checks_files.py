"""Quality checks on each source workbook, read as it really is (see readers.py).

Every check takes the table and the settings and returns a list of ``Finding``.  A check that
finds nothing returns ``[]``.  Checks never change the file or the program's data.
"""
from __future__ import annotations

import re

import pandas as pd

from calculate.analysis import layout_repair
from calculate.analysis.findings import Examples, Finding, Severity
from calculate.analysis.readers import (
    RawTable, to_dates, to_numbers, to_text, year_of_text,
)
from calculate.analysis.settings import AnalysisSettings

AREA = "Source files"


def _n(count: int, noun: str) -> str:
    """"1 row" / "3,234 rows"."""
    return f"{count:,} {noun}" + ("" if count == 1 else "s")
_RGB = re.compile(r"^RGB\s*\(", re.IGNORECASE)


def _rows(table: RawTable, index, text) -> Examples:
    """Evidence for affected rows, using a unique Partita identifier when the file has one."""
    indexes = list(index)
    partita_column = _unique_partita_column(table, indexes)
    identifier_name = "PARTITADFM" if table.key == "dfm" else "Partita Col"
    lines, items = [], []
    for i in indexes:
        detail = text(i)
        row = table.excel_row(i)
        reference = _row_reference(table, i, partita_column)
        if reference.startswith(f"{identifier_name} "):
            item = {identifier_name: reference.removeprefix(f"{identifier_name} "), "Detail": detail}
            if table.key != "dfm":
                item = {"Excel row": row, **item}
        else:
            item = {"Excel row": row, "Detail": detail}
        lines.append(f"{reference}: {detail}")
        items.append(item)
    return Examples.of(lines, items)


def _unique_partita_column(table: RawTable, indexes=None) -> str | None:
    """Find a Partita-like column whose populated identifiers do not repeat."""
    if table.key == "dfm":
        column = table.column("PARTITADFM")
        if column is None:
            return None
        # The whole column, like every other source: an identifier that also appears in a row that is not listed does not
        # point at one row, so the Excel row number is used instead.
        values = to_text(table.frame[column])
        values = values.str.casefold().str.replace(r"\.0+$", "", regex=True)
        populated = values[values != ""]
        return column if not populated.empty and not populated.duplicated().any() else None

    candidates = []
    for column in table.frame.columns:
        header = re.sub(r"[^a-z0-9]", "", str(column).casefold())
        if "partit" not in header and "partia" not in header:
            continue
        if header.endswith(("gg", "med", "elvy")):
            continue
        values = to_text(table.frame[column]).str.casefold().str.replace(r"\.0+$", "", regex=True)
        populated = values[values != ""]
        if populated.empty or populated.duplicated().any():
            continue
        score = 2 if "col" in header or "color" in header else 1
        candidates.append((score, column))
    if not candidates:
        return None
    best_score = max(score for score, _ in candidates)
    best = [column for score, column in candidates if score == best_score]
    return best[0] if len(best) == 1 else None


def _row_reference(table: RawTable, index, partita_column: str | None) -> str:
    if partita_column is not None:
        value = table.frame.at[index, partita_column]
        if not pd.isna(value):
            value = str(value).strip()
            if value and value.casefold() not in {"nan", "nat"}:
                value = re.sub(r"\.0+$", "", value)
                label = "PARTITADFM" if table.key == "dfm" else "Partita Col"
                return f"{label} {value}"
    return f"row {table.excel_row(index)}"


def _severity_by_share(count: int, total: int, settings: AnalysisSettings) -> Severity:
    return Severity.MEDIUM if total and count / total >= settings.duplicate_share_medium else Severity.LOW


# ---------------------------------------------------------------------------
# every source
# ---------------------------------------------------------------------------
def check_duplicate_rows(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    frame = table.frame
    if table.key == "listini":
        # LISTINI is an extracted table.  The useful duplicate identity is the
        # business key used by the price screen, not every cell in the export
        # row (exports often differ in metadata while representing the same
        # article/colour/level/price record).
        article = table.column("CLARTICOLO")
        colour = table.column("CLCOLORE")
        level = table.column("LIVELLOLPZ")
        price_column = table.column("PREZZOLPZ")
        if all((article, colour, level, price_column)):
            duplicate_key = pd.DataFrame({
                "Articolo": to_text(frame[article]),
                "Code": to_text(frame[colour]),
                "Lvl": to_text(frame[level]),
                "Prezzo": to_text(frame[price_column]),
            }, index=frame.index)
            duplicate_key = duplicate_key.replace({"nan": "", "nat": ""})
            has_identity = duplicate_key[["Articolo", "Lvl", "Prezzo"]].ne("").all(axis=1)
            duplicated = duplicate_key.duplicated(keep="first") & has_identity
            count = int(duplicated.sum())
            if count:
                first_seen: dict[tuple, int] = {}
                lines, items = [], []
                for index, values in duplicate_key.loc[duplicate_key.index].iterrows():
                    key = tuple(values)
                    first_seen.setdefault(key, index)
                for index in frame.index[duplicated]:
                    values = duplicate_key.loc[index]
                    first = first_seen[tuple(values)]
                    row = table.excel_row(index)
                    first_row = table.excel_row(first)
                    label = (f"Articolo {values['Articolo']} / Code {values['Code']} / "
                             f"Lvl {values['Lvl']} / Prezzo {values['Prezzo']}")
                    lines.append(f"{label}: row {row} repeats row {first_row}")
                    items.append({
                        "Code": values["Code"],
                        "Articolo": values["Articolo"],
                        "Lvl": values["Lvl"],
                        "Prezzo": values["Prezzo"],
                        "Excel row": row,
                        "Repeats row": first_row,
                        "Suggested fix": f"Delete the duplicate system record from row {row}; keep row {first_row}",
                    })
                share = count / max(len(frame), 1)
                return [Finding(
                    check="listini.duplicate_rows", area=AREA, source="listini",
                    severity=_severity_by_share(count, len(frame), settings),
                    title=f"{table.path.name}: {_n(count, 'duplicate Listini row')} ({share:.1%})",
                    detail=("These Listini records have the same Articolo, colour Code, Lvl and Prezzo. "
                            "The Excel row is shown only as a reference; remove the duplicate record from the system."),
                    action="Delete the duplicate Listini record in the system and keep the first record shown.",
                    count=count, examples=Examples.of(lines, items), page="Prezzi",
                )]
    duplicated = frame.duplicated(keep="first")
    count = int(duplicated.sum())
    if not count:
        return []
    # only the rows that take part in a duplication are turned into keys (LISTINI has 33,000 rows)
    involved = frame[frame.duplicated(keep=False)].astype(str)
    first_seen: dict[tuple, int] = {}
    for index, key in zip(involved.index, involved.itertuples(index=False, name=None)):
        first_seen.setdefault(key, index)
    lines, items = [], []
    for index in frame.index[duplicated]:
        first = table.excel_row(first_seen[tuple(involved.loc[index])])
        lines.append(f"row {table.excel_row(index)} repeats row {first}")
        items.append({"Excel row": table.excel_row(index), "Repeats row": first,
                      "Suggested fix": f"Delete row {table.excel_row(index)}: it repeats row {first}"})
    share = count / max(len(frame), 1)
    return [Finding(
        check=f"{table.key}.duplicate_rows", area=AREA, source=table.key,
        severity=_severity_by_share(count, len(frame), settings),
        title=f"{table.path.name}: {_n(count, 'duplicate row')} ({share:.1%})",
        detail=("The same row appears more than once with identical content. Totals taken straight from "
                "the file (kg, rows, prices) count them twice; the program's loaders keep one copy of "
                "some sources and not of others."),
        action="Check the report/query that exports this file for a join that repeats rows.",
        count=count, examples=Examples.of(lines, items), page="",
    )]


def check_repeated_header(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    if not table.repeated_headers:
        return []
    rows = [table.excel_row(i) for i in table.repeated_headers]
    return [Finding(
        check=f"{table.key}.repeated_header", area=AREA, source=table.key, severity=Severity.INFO,
        title=f"{table.path.name}: header repeated inside the data ({len(rows)}x)",
        detail="The export repeats its column names as a data row. The program removes it, so nothing is lost.",
        action="No action needed; it only matters to anyone who reads the file with another tool.",
        count=len(rows), examples=Examples.of([f"row {r}" for r in rows], [{"Excel row": r, "Detail": "header repeated inside the data", "Suggested fix": "None needed: the program removes it"} for r in rows]),
    )]


GENERIC_CHECKS = (check_duplicate_rows, check_repeated_header)


# ---------------------------------------------------------------------------
# PRODUZIONE
# ---------------------------------------------------------------------------
def _rgb_column(frame: pd.DataFrame) -> str | None:
    """The column that holds the colour: the one where most cells look like RGB(r/g/b)."""
    best, best_share = None, 0.0
    for column in frame.columns:
        text = to_text(frame[column])
        share = float(text.str.match(_RGB).mean()) if len(text) else 0.0
        if share > best_share:
            best, best_share = column, share
    return best if best_share >= 0.5 else None


def shifted_production_rows(frame: pd.DataFrame) -> pd.Series | None:
    """Rows of PRODUZIONE whose colour sits outside the colour column (None when no colour column is found)."""
    rgb = _rgb_column(frame)
    if rgb is None:
        return None
    mask = pd.Series(False, index=frame.index)
    for column in frame.columns:
        if column != rgb:
            mask |= to_text(frame[column]).str.match(_RGB)
    return mask & ~to_text(frame[rgb]).str.match(_RGB)


def check_produzione_shifted(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    frame = table.frame
    mask = shifted_production_rows(frame)
    if mask is None:
        return []
    count = int(mask.sum())
    if not count:
        return []
    start = table.series("Start")
    recent = 0
    if start is not None:
        when = to_dates(start)
        recent = int((mask & (when >= pd.Timestamp(settings.now) - pd.Timedelta(days=settings.recent_days))).sum())
    machine = table.column("Machine Name")
    latest = ""
    if start is not None:
        last = to_dates(start)[mask].max()
        latest = f" The latest of them is from {last:%d/%m/%Y}." if not pd.isna(last) else ""

    return [Finding(
        check="produzione.shifted_columns", area=AREA, source="produzione",
        severity=Severity.HIGH if recent else Severity.MEDIUM,
        title=f"PRODUZIONE: {_n(count, 'row')} with shifted cells ({recent} in the last {settings.recent_days} days)",
        detail=("In these rows two extra numbers sit in front of Codice, Process / Process type are missing and Start / End are "
                "repeated, so Codice to Color RGB, and the time columns, are out of place: the colour (RGB) is under "
                "'Process type' and 'Color RGB' holds the customer. The Machine Timeline takes the colour from 'Color RGB', so "
                "these batches get no colour there (checked with the program's own loader: none of these Partite reaches its "
                "colour list). The Data Analysis figures realign them first; the file itself stays wrong until it is fixed." + latest),
        action="Run tools/fix_produzione.py on the file: it writes a corrected copy and a log of every cell it moved or took out "
               "(the two extra numbers and the repeated times are listed in the log, not lost).",
        count=count, examples=_rows(table, frame.index[mask],
                                    lambda i: f"Machine {frame.at[i, machine]}" if machine else "shifted cells"),
        page="Overview",
    )]


def _row_kinds(table: RawTable):
    repaired = layout_repair.repair_frame(table.frame)
    return repaired[1] if repaired is not None else None


def check_produzione_times_shifted(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    kinds = _row_kinds(table)
    if kinds is None:
        return []
    mask = kinds == layout_repair.LEFT_SHIFT
    count = int(mask.sum())
    if not count:
        return []
    start = table.series("Start")
    latest = ""
    if start is not None:
        last = to_dates(start)[mask].max()
        latest = f" The latest of them is from {last:%d/%m/%Y}." if not pd.isna(last) else ""
    machine = table.column("Machine Name")
    return [Finding(
        check="produzione.times_shifted_left", area=AREA, source="produzione", severity=Severity.MEDIUM,
        title=f"PRODUZIONE: {_n(count, 'row')} with the time cells one column to the left",
        detail=("In these rows 'Actual time' is empty and every cell after it sits one column too far left: 'Time Diff.' holds "
                "the actual time, 'Adds #' the difference, 'Alarms #' the number of adds, and so on up to the last column. Any "
                "average of alarms, manual operations or times taken from the file is wrong for them (the Data Analysis "
                "figures realign them first)." + latest),
        action="Run tools/fix_produzione.py on the file: it moves the cells back (only when Time Diff. = Actual - Theoric "
               "holds afterwards) and logs every row it touched.",
        count=count, examples=_rows(table, table.frame.index[mask],
                                    lambda i: f"Machine {table.frame.at[i, machine]}" if machine else "time cells shifted"),
    )]


def check_produzione_dyeing_day(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    repaired = layout_repair.repair_frame(table.frame)        # judged after the cells are back in place (a shifted row holds a count there)
    if repaired is None:
        return []
    frame, _kinds = repaired
    layout = layout_repair.Layout.from_columns(frame.columns)
    if layout.date >= len(frame.columns):
        return []
    column = frame.iloc[:, layout.date]
    has_date = column.map(lambda v: hasattr(v, "year") and not isinstance(v, str))
    has_end = to_dates(frame.iloc[:, layout.end]).notna()
    missing = ~has_date & has_end
    count = int(missing.sum())
    if not count:
        return []
    numbers = int((missing & column.map(lambda v: isinstance(v, (int, float)) and v == v)).sum())
    first_with = frame.index[has_date].min() if has_date.any() else None
    partita_column = _unique_partita_column(table)
    ends = frame.iloc[:, layout.end]
    return [Finding(
        check="produzione.no_dyeing_day", area=AREA, source="produzione", severity=Severity.LOW,
        title=f"PRODUZIONE: {_n(count, 'row')} without the dyeing day in the last column",
        detail=("The last (unnamed) column holds the day the colour was dyed. "
                + (f"The report only fills it from {_row_reference(table, first_with, partita_column)} on. "
                   if first_with is not None else "")
                + (f"{_n(numbers, 'row')} hold{'s' if numbers == 1 else ''} a number there instead of a date. " if numbers else "")
                + "It is the End day in 99% of the rows that have it, so it can be filled for the others."),
        action=("tools/fix_produzione.py fills it for a run that starts and ends on the same day, and for a run that crosses midnight "
                "only when the file's own dated rows prove it is dated by its End day; the rest are listed for review. "
                "A date that is already there is never changed."),
        count=count, examples=_rows(table, frame.index[missing], lambda i: f"End {ends[i]}"),
    )]


def check_produzione_actual_empty(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    repaired = layout_repair.repair_frame(table.frame)
    if repaired is None:
        return []
    frame, _kinds = repaired
    layout = layout_repair.Layout.from_columns(frame.columns)
    actual = to_text(frame.iloc[:, layout.actual]) == ""
    has_diff = to_text(frame.iloc[:, layout.diff]) != ""
    mask = actual & has_diff
    count = int(mask.sum())
    if not count:
        return []
    start = table.series("Start")
    span = ""
    if start is not None:
        when = to_dates(start)[mask]
        if when.notna().any():
            span = f" They run from {when.min():%d/%m/%Y} to {when.max():%d/%m/%Y}."
    return [Finding(
        check="produzione.actual_time_empty", area=AREA, source="produzione", severity=Severity.LOW,
        title=f"PRODUZIONE: {_n(count, 'row')} with an empty Actual time",
        detail=("The row has its Theoric Time and Time Diff. but no Actual time, so a report that reads Actual time skips it. "
                "Actual = Theoric + Diff matches End - Start as often as the real Actual time does, so the Data Analysis "
                "figures rebuild it." + span),
        action="Not changed in the corrected file. Ask for the Actual time to be exported, or tell me to fill it in as Theoric + Diff.",
        count=count, examples=_rows(table, table.frame.index[mask], lambda i: "Actual time empty"),
    )]


def check_produzione_times(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    start_raw, end_raw = table.series("Start"), table.series("End")
    if start_raw is None or end_raw is None:
        return []
    start, end = to_dates(start_raw), to_dates(end_raw)
    has_text = (to_text(start_raw) != "") | (to_text(end_raw) != "")
    unreadable = has_text & (start.isna() | end.isna())
    hours = (end - start).dt.total_seconds() / 3600
    reversed_ = hours < 0
    too_long = hours > settings.run_max_hours
    too_short = (hours >= 0) & (hours < settings.run_min_minutes / 60)
    findings = []
    for mask, check, title, detail in (
        (unreadable, "produzione.unreadable_times", "Start/End that cannot be read as a date",
         "The row has a Start or End text that is not a date, so it is left out of any duration, lateness or timeline figure."),
        (reversed_, "produzione.end_before_start", "End earlier than Start",
         "The run finishes before it starts, so its duration is negative in any figure built from these two columns."),
        (too_long, "produzione.run_too_long", f"runs longer than {settings.run_max_hours:.0f} hours",
         "A dyeing run this long is either a forgotten stop or a wrong date; it inflates machine hours and average duration."),
        (too_short, "produzione.run_too_short", f"runs shorter than {settings.run_min_minutes:.0f} minutes",
         "A run this short is usually an aborted start or a test, and it pulls the average duration down."),
    ):
        count = int(mask.sum())
        if count:
            findings.append(Finding(
                check=check, area=AREA, source="produzione", severity=Severity.MEDIUM if check != "produzione.run_too_short" else Severity.LOW,
                title=f"PRODUZIONE: {count} {title.replace('runs ', 'run ') if count == 1 else title}", detail=detail,
                action="Open the listed rows in the source report and correct or exclude them.",
                count=count,
                examples=_rows(table, table.frame.index[mask], lambda i: f"Start {start_raw[i]} / End {end_raw[i]}"),
            ))
    return findings


def check_produzione_machine_names(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    code, name = table.series("Machine"), table.series("Machine Name")
    if code is None or name is None:
        return []
    pairs = pd.DataFrame({"code": to_text(code).str.replace(r"\.0$", "", regex=True), "name": to_text(name)})
    pairs = pairs[(pairs["code"] != "") & (pairs["name"] != "")]
    if pairs.empty:
        return []
    usual = pairs.groupby("code")["name"].agg(lambda s: s.value_counts().index[0])
    odd = pairs[pairs["name"] != pairs["code"].map(usual)]
    if odd.empty:
        return []
    lines, items = [], []
    partita_column = _unique_partita_column(table)
    for i, row in odd.iterrows():
        usual_name = usual[row.code]
        reference = _row_reference(table, i, partita_column)
        lines.append(f"{reference}: code {row.code} is {row['name']} here, {usual_name} in the other rows of that code")
        item = {"Excel row": table.excel_row(i), "Machine code": row.code, "Machine name in this row": row["name"],
                "Usual name for this code": usual_name,
                "Suggested fix": f"Change the machine name to {usual_name} (or the code, if the code is the wrong one)"}
        if reference.startswith("Partita Col "):
            item["Partita Col"] = reference.removeprefix("Partita Col ")
        items.append(item)
    return [Finding(
        check="produzione.machine_code_vs_name", area=AREA, source="produzione", severity=Severity.LOW,
        title=f"PRODUZIONE: {_n(len(odd), 'row')} whose machine code and machine name disagree",
        detail=("Each machine code is normally written with one machine name. A row with another name is counted under the "
                "wrong machine in any total by machine name (and under the right one in a total by code)."),
        action="Correct the machine in the source report for these rows.",
        count=len(odd), examples=Examples.of(lines, items),
    )]


def check_produzione_weight(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    weight_raw = table.series("Peso")
    if weight_raw is None:
        return []
    weight = to_numbers(weight_raw)
    bad = weight.isna() | (weight <= 0)
    count = int(bad.sum())
    if not count:
        return []
    return [Finding(
        check="produzione.bad_weight", area=AREA, source="produzione", severity=Severity.MEDIUM,
        title=f"PRODUZIONE: {_n(count, 'row')} with no weight (Peso empty or 0)",
        detail="Rows without a weight add nothing to the kilos per machine or per day and make load figures too low.",
        action="Check whether these were test runs; if not, the weight is missing in the source report.",
        count=count, examples=_rows(table, table.frame.index[bad], lambda i: f"Peso = {weight_raw[i]!r}"),
    )]


# ---------------------------------------------------------------------------
# DFM
# ---------------------------------------------------------------------------
DFM_DATE_COLUMNS = ("DATAINS", "DATARIEN", "DATACONS", "DATA_USCITA", "DATA_CLIENTE")


def check_dfm_dates(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    low = settings.now.year - settings.min_plausible_years_back
    high = settings.now.year + settings.max_plausible_years_ahead
    disposition = table.column("DISPOSIZIONEDFM")
    findings = []
    for name in DFM_DATE_COLUMNS:
        raw = table.series(name)
        if raw is None:
            continue
        text = to_text(raw)
        years = text.map(year_of_text)
        bad = years.notna() & ((years < low) | (years > high))
        count = int(bad.sum())
        if not count:
            continue
        findings.append(Finding(
            check=f"dfm.implausible_dates.{name.lower()}", area=AREA, source="dfm", severity=Severity.MEDIUM,
            title=f"DFM: {_n(count, 'row')} with an implausible {name} (year before {low} or after {high})",
            detail=("These dates are typing errors (for example 30/10/2204). Any delay or lead-time figure that "
                    "uses this date gets absurd values (the file's own RITARDO column shows tens of thousands "
                    "of days for them) and spoils averages by customer or period."),
            action="Correct the date in the system that issues the disposition, then export again.",
            count=count,
            examples=_rows(table, table.frame.index[bad],
                           lambda i: f"{('Disposizione ' + str(table.frame.at[i, disposition]) + ', ') if disposition else ''}{name} = {text[i]}"),
            page="Ordine Med",
        ))
    return findings


# ---------------------------------------------------------------------------
# LISTINI
# ---------------------------------------------------------------------------
LISTINI_ITEM = ("ARTICOLOLPZ", "CLARTICOLO", "CLCOLORE")   # what a price line is for: an article, an article class or a colour
LISTINI_KEY = ("LISTINOLPZ", "ARTICOLOLPZ", "CLARTICOLO", "LIVELLOLPZ", "CLCOLORE", "DATAINIZIOVAL", "DATAFINEVAL")


def check_listini_prices(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    price_raw = table.series("PREZZOLPZ")
    if price_raw is None:
        return []
    price = to_numbers(price_raw)
    findings = []
    item_columns = [c for c in (table.column(k) for k in LISTINI_ITEM) if c]
    has_item = pd.Series(True, index=table.frame.index)
    if item_columns:
        has_item = pd.concat([to_text(table.frame[c]) != "" for c in item_columns], axis=1).any(axis=1)
        no_item = ~has_item
        count = int(no_item.sum())
        if count:
            findings.append(Finding(
                check="listini.no_item", area=AREA, source="listini", severity=Severity.LOW,
                title=f"LISTINI: {_n(count, 'price line')} that name no article, article class or colour",
                detail=("A price with nothing to attach it to cannot match any order, so the price check never uses "
                        "these lines; they only make the file larger."),
                action="Check the price-list export: these lines usually come from a join that lost the article.",
                count=count, examples=_rows(table, table.frame.index[no_item], lambda i: f"PREZZOLPZ = {price_raw[i]!r}"),
                page="Prezzi",
            ))
    key_columns = [c for c in (table.column(k) for k in LISTINI_KEY) if c]
    if key_columns:
        keyed = pd.DataFrame({c: to_text(table.frame[c]) for c in key_columns})
        keyed["_price"] = price.round(6)
        keyed = keyed[keyed["_price"].notna() & has_item]
        distinct = keyed.groupby(key_columns, dropna=False)["_price"].nunique()
        conflicts = distinct[distinct > 1]
        if len(conflicts):
            lines, items = [], []
            for key in list(conflicts.index):
                key = key if isinstance(key, tuple) else (key,)
                mask = pd.Series(True, index=keyed.index)
                for column, value in zip(key_columns, key):
                    mask &= keyed[column] == value
                prices = sorted(keyed.loc[mask, "_price"].unique())
                rows_involved = [table.excel_row(i) for i in keyed.index[mask]]
                label = " / ".join(str(v) for v in key if v)[:60]
                price_text = ", ".join(f"{p:g}" for p in prices[:6])
                lines.append(f"{label}: prices {price_text}")
                items.append({"Price line": label, "Prices in the file": price_text,
                              "Excel rows": ", ".join(str(r) for r in rows_involved),
                              "Suggested fix": "Keep one price for this item and period; delete or correct the other line(s)"})
            findings.append(Finding(
                check="listini.conflicting_prices", area=AREA, source="listini", severity=Severity.HIGH,
                title=f"LISTINI: {_n(len(conflicts), 'price list')} with two different prices for the same item and period",
                detail=("The same price list, article, level and colour, valid over the same dates, has more than "
                        "one price. Which one the program picks depends on row order, so an order can be priced "
                        "differently from one run to the next."),
                action="Remove or correct the wrong line in the price list (Wincoint) and export again.",
                count=int(len(conflicts)), examples=Examples.of(lines, items), page="Prezzi",
            ))
    bad = price.isna() | (price <= 0)
    count = int(bad.sum())
    if count:
        findings.append(Finding(
            check="listini.bad_price", area=AREA, source="listini", severity=Severity.MEDIUM,
            title=f"LISTINI: {_n(count, 'line')} with no price or a price of 0",
            detail="An article priced at 0 (or without a price) is read as 'no price' and raises price warnings on its orders.",
            action="Fill in the price in the price list or remove the line if the article is not sold.",
            count=count, examples=_rows(table, table.frame.index[bad], lambda i: f"PREZZOLPZ = {price_raw[i]!r}"),
            page="Prezzi",
        ))
    return findings


# ---------------------------------------------------------------------------
# MAGAZINO / USCITA / QUALITA / WINCOINT / ARTICOLI / COPERTURA
# ---------------------------------------------------------------------------
def check_magazino_stock(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    stock_raw = table.series("ESISTENZA")
    if stock_raw is None:
        return []
    stock = to_numbers(stock_raw)
    bad = stock < 0
    count = int(bad.sum())
    if not count:
        return []
    return [Finding(
        check="magazino.negative_stock", area=AREA, source="magazino", severity=Severity.MEDIUM,
        title=f"MAGAZINO: {_n(count, 'line')} with negative stock",
        detail="Negative stock lowers the yarn availability shown on Magazino Filato and in the orders that use it.",
        action="Correct the stock movement in the warehouse system (a missing receipt or a double issue).",
        count=count, examples=_rows(table, table.frame.index[bad], lambda i: f"ESISTENZA = {stock_raw[i]!r}"),
        page="Magazino Filato",
    )]


def check_movement_dates(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    raw = table.series("Data Mandato")
    if raw is None:
        return []
    text = to_text(raw)
    when = to_dates(raw)
    unreadable = (text != "") & when.isna()
    future = when > pd.Timestamp(settings.now) + pd.Timedelta(days=1)
    findings = []
    for mask, suffix, title, detail in (
        (unreadable, "unreadable_dates", "dates that cannot be read",
         "Rows whose date is not readable never reach the Situazione columns that come from this file."),
        (future, "future_dates", "dates in the future",
         "A movement dated after today is a typing error; it would show a batch as shipped/checked on a day that has not come."),
    ):
        count = int(mask.sum())
        if count:
            findings.append(Finding(
                check=f"{table.key}.{suffix}", area=AREA, source=table.key, severity=Severity.MEDIUM,
                title=f"{table.key.upper()}: {count} {title}", detail=detail,
                action="Correct the movement date in the warehouse system.", count=count,
                examples=_rows(table, table.frame.index[mask], lambda i: f"Data Mandato = {raw[i]!r}"), page="Situazione",
            ))
    return findings


def check_wincoint_rows(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    customer = table.series("Cliente")
    if customer is None:
        return []
    customer_text = to_text(customer)
    unique_partita = _unique_partita_column(table)
    real = (customer_text != "") & ~customer_text.str.upper().str.startswith("TOTALE")
    frame = table.frame[real]
    findings = []

    def add(check, mask, title, detail, action, severity):
        count = int(mask.sum())
        if count:
            partita = table.column("Partita")
            findings.append(Finding(
                check=check, area=AREA, source="wincoint", severity=severity,
                title=f"WINCOINT: {_n(count, 'order')} {title}", detail=detail, action=action, count=count,
                examples=_rows(table, frame.index[mask],
                               lambda i: f"{customer_text[i]}" + (
                                   f", Partita {frame.at[i, partita]}" if partita and unique_partita is None else "")),
                page="Situazione",
            ))

    order_date = to_dates(frame[table.column("Data")]) if table.column("Data") else None
    delivery_column = table.column("Consegna")
    delivery = to_dates(frame[delivery_column]) if delivery_column else None
    if delivery is not None:
        add("wincoint.no_delivery_date", delivery.isna(), "without a delivery date",
            "Without a delivery date the order has no lateness and does not sort into the delivery plan.",
            "Enter the delivery date in the order.", Severity.MEDIUM)
        if order_date is not None:
            add("wincoint.delivery_before_order", delivery < order_date, "with a delivery date before the order date",
                "Such an order is late from the day it is entered; the date is usually mistyped.",
                "Correct the delivery or the order date.", Severity.MEDIUM)
    price_column = table.column("Prezzo")
    if price_column:
        add("wincoint.no_price", to_text(frame[price_column]) == "", "without a price",
            "The price check cannot compare an order with the price list when the order has no price.",
            "Enter the price in the order.", Severity.LOW)
    partita_column = table.column("Partita")
    if partita_column:
        add("wincoint.no_partita", to_text(frame[partita_column]) == "", "without a Partita",
            "The program tracks an order by its Partita, so it ignores these lines (they are not in Situazione).",
            "Assign the Partita, or confirm the order is not to be planned yet.", Severity.LOW)
    return findings


def check_articoli(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    article, titolo = table.series("Articolo Filato"), table.series("TITOLO")
    if article is None:
        return []
    findings = []
    names = to_text(article)
    if titolo is not None:
        titles = to_text(titolo)
        pairs = pd.DataFrame({"a": names, "t": titles})
        pairs = pairs[pairs["a"] != ""]
        conflict = pairs.groupby("a")["t"].nunique()
        conflict = conflict[conflict > 1]
        if len(conflict):
            findings.append(Finding(
                check="articoli.conflicting_titles", area=AREA, source="articoli", severity=Severity.MEDIUM,
                title=f"ARTICOLI: {_n(len(conflict), 'article')} listed with different Titolo",
                detail="The program keeps one Titolo per article, so which one wins is arbitrary; Biglietti and the price check use it.",
                action="Keep a single line per article in the Articoli list.", count=int(len(conflict)),
                examples=Examples.of(
                    [f"{a}: {', '.join(sorted(set(pairs.loc[pairs['a'] == a, 't'])))}" for a in conflict.index],
                    [{"Articolo": a, "Titolo values": ", ".join(sorted(set(pairs.loc[pairs['a'] == a, 't']))),
                      "Suggested fix": "Keep one line for this article with the right Titolo"} for a in conflict.index]),
                page="Master Data",
            ))
        blank = (names != "") & (titles == "")
        count = int(blank.sum())
        if count:
            findings.append(Finding(
                check="articoli.no_titolo", area=AREA, source="articoli", severity=Severity.LOW,
                title=f"ARTICOLI: {_n(count, 'article')} without a Titolo",
                detail="These articles get no yarn count in Biglietti and in the price check.",
                action="Fill in the Titolo.", count=count,
                examples=_rows(table, table.frame.index[blank], lambda i: str(names[i])), page="Master Data",
            ))
    return findings


_STAMP = re.compile(r"\b(\d{2}\.\d{2}\.\d{2,4})\s+(\d{1,2}:\d{2}(?::\d{2})?)\s*([ap]m)?", re.IGNORECASE)


def check_copertura_queue(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    findings = []
    stamp = next((m for cell in table.top_cells if (m := _STAMP.search(cell))), None)
    if stamp:
        printed = to_dates(pd.Series([" ".join(p for p in stamp.groups() if p).upper()]))
        printed = printed.iloc[0]
        if pd.isna(printed):
            printed = to_dates(pd.Series([stamp.group(1) + " " + stamp.group(2)])).iloc[0]
        if not pd.isna(printed):
            age = (pd.Timestamp(settings.now) - printed).total_seconds() / 86400
            if age > settings.stale_days:
                findings.append(Finding(
                    check="copertura.stale_queue", area=AREA, source="copertura", severity=Severity.MEDIUM,
                    title=f"COPERTURA: the machine queue was printed {age:.0f} days ago",
                    detail=("The planned dates, the Machine Timeline and the delivery estimates are built from this "
                            "queue, so they show the plant as it was on the print date, not today."),
                    action="Export the Batch Queue again and upload it.", count=1,
                    examples=(f"printed {printed:%d.%m.%Y %H:%M}",), page="Overview",
                ))
    return findings


def check_copertura_machines(table: RawTable, settings: AnalysisSettings) -> list[Finding]:
    machine = table.series("Machine")
    if machine is None:
        return []
    from calculate.constants import MACHINE_NUMBER_BY_CODE
    if not MACHINE_NUMBER_BY_CODE:
        return []           # the machine table (Master Data) is empty: nothing to compare with
    text = to_text(machine)
    text = text[text != ""]
    unknown = text[~text.map(lambda v: v.isdigit() and int(v) in MACHINE_NUMBER_BY_CODE)]
    if unknown.empty:
        return []
    codes = sorted(set(unknown))
    return [Finding(
        check="copertura.unknown_machines", area=AREA, source="copertura", severity=Severity.MEDIUM,
        title=f"COPERTURA: {_n(len(unknown), 'queue line')} on machine codes that Master Data does not know",
        detail="Batches on a machine that is not in Master Data cannot be placed on the Machine Timeline or counted in the machine loads.",
        action="Add the machine to Master Data > Machines, or fix the code in the queue.",
        count=int(len(unknown)),
        examples=Examples.of([f"machine code {c}" for c in codes],
                             [{"Excel row": table.excel_row(i), "Machine code": code,
                               "Suggested fix": f"Add machine code {code} to Master Data > Machines, or correct the code in the queue"}
                              for i, code in unknown.items()]),
        page="Master Data",
    )]


PER_SOURCE_CHECKS: dict[str, tuple] = {
    "produzione": (check_produzione_shifted, check_produzione_times_shifted, check_produzione_dyeing_day,
                   check_produzione_actual_empty, check_produzione_machine_names, check_produzione_times,
                   check_produzione_weight),
    "dfm": (check_dfm_dates,),
    "listini": (check_listini_prices,),
    "magazino": (check_magazino_stock,),
    "uscita": (check_movement_dates,),
    "qualita": (check_movement_dates,),
    "wincoint": (check_wincoint_rows,),
    "articoli": (check_articoli,),
    "copertura": (check_copertura_queue, check_copertura_machines),
}
