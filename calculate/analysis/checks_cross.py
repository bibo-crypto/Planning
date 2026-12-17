"""Checks that compare two source files with each other (the keys must exist on both sides)."""
from __future__ import annotations

import pandas as pd

from calculate.analysis.findings import Examples, Finding, Severity
from calculate.analysis.readers import RawTable, to_dates, to_text
from calculate.analysis.settings import AnalysisSettings

AREA = "Between files"


def _codes(table: RawTable, column: str) -> set[str]:
    name = table.column(column)
    if name is None:
        return set()
    values = to_text(table.frame[name])
    return {v for v in values if v}


def _where(table: RawTable, column: str, wanted, frame=None) -> dict[str, list[int]]:
    """Excel rows of *table* where each code of *wanted* appears (so the problem can be found in the file)."""
    name = table.column(column)
    found: dict[str, list[int]] = {code: [] for code in wanted}
    if name is None:
        return found
    values = to_text((frame if frame is not None else table.frame)[name])
    for index, value in values.items():
        if value in found:
            found[value].append(table.excel_row(index))
    return found


def _evidence(table: RawTable, column: str, missing, label: str, fix: str, frame=None) -> Examples:
    rows = _where(table, column, missing, frame)
    return Examples.of([f"{label} {code}" for code in missing],
                       [{label: code, "Excel rows": ", ".join(str(r) for r in rows[code]), "Suggested fix": fix} for code in missing])


def _missing(source: set[str], reference: set[str]) -> list[str]:
    return sorted(source - reference)


def _severity(missing: int, total: int) -> Severity:
    return Severity.MEDIUM if total and missing / total >= 0.02 else Severity.LOW


def check_produzione_vs_dfm(tables: dict[str, RawTable], settings: AnalysisSettings) -> list[Finding]:
    if "produzione" not in tables or "dfm" not in tables:
        return []
    produced = _codes(tables["produzione"], "Partia Col")
    known = _codes(tables["dfm"], "PARTITADFM")
    if not produced or not known:
        return []
    missing = _missing(produced, known)
    if not missing:
        return []
    return [Finding(
        check="cross.produzione_not_in_dfm", area=AREA, source="produzione", severity=_severity(len(missing), len(produced)),
        title=f"{len(missing)} of {len(produced):,} Partite in PRODUZIONE are not in DFM",
        detail=("These Partite were dyed but have no disposition in the DFM file, so their machine, article and "
                "colour cannot be matched: they are missing from any figure that joins production with DFM "
                "(or the DFM export is older than the production export)."),
        action="Export DFM again; if they are still missing, check the Partita code typed on the dyeing ticket.",
        count=len(missing),
        examples=_evidence(tables["produzione"], "Partia Col", missing, "Partita",
                           "Find this Partita in DFM (export it again) or correct the Partita code in PRODUZIONE"),
    )]


def check_uscita_vs_dfm(tables: dict[str, RawTable], settings: AnalysisSettings) -> list[Finding]:
    if "uscita" not in tables or "dfm" not in tables:
        return []
    shipped = _codes(tables["uscita"], "Partita")
    known = _codes(tables["dfm"], "PARTITADFM")
    if not shipped or not known:
        return []
    missing = _missing(shipped, known)
    if not missing:
        return []
    return [Finding(
        check="cross.uscita_not_in_dfm", area=AREA, source="uscita", severity=_severity(len(missing), len(shipped)),
        title=f"{len(missing)} of {len(shipped):,} Partite in USCITA are not in DFM",
        detail="Shipped Partite with no disposition in DFM cannot be tied to a machine or a customer order.",
        action="Check the Partita on the exit movement, or export DFM again.",
        count=len(missing),
        examples=_evidence(tables["uscita"], "Partita", missing, "Partita",
                           "Check the Partita on the exit movement in USCITA, or export DFM again"),
    )]


def check_dfm_articles_vs_articoli(tables: dict[str, RawTable], settings: AnalysisSettings) -> list[Finding]:
    if "dfm" not in tables or "articoli" not in tables:
        return []
    dfm = tables["dfm"]
    article_col, date_col = dfm.column("ARTICOLODFM"), dfm.column("DATAINS")
    if article_col is None:
        return []
    frame = dfm.frame
    if date_col is not None:
        since = pd.Timestamp(settings.now) - pd.Timedelta(days=365)
        frame = frame[to_dates(frame[date_col]) >= since]
    used = {v for v in to_text(frame[article_col]) if v}
    listed = _codes(tables["articoli"], "Articolo Filato")
    if not used or not listed:
        return []
    missing = _missing(used, listed)
    if not missing:
        return []
    return [Finding(
        check="cross.dfm_articles_not_in_articoli", area=AREA, source="articoli", severity=Severity.LOW,
        title=f"{len(missing)} articles used in the last 12 months are not in the Articoli list",
        detail="Without a line in Articoli the program has no Titolo/Marca for these articles (Biglietti, price check).",
        action="Add the articles to the Articoli export (or to Master Data if you keep them there).",
        count=len(missing),
        examples=_evidence(dfm, "ARTICOLODFM", missing, "Articolo", "Add this article to the Articoli export (or to Master Data)", frame),
        page="Master Data",
    )]


def check_master_data_machines(tables: dict[str, RawTable], settings: AnalysisSettings) -> list[Finding]:
    """Machine codes in Master Data against the codes PRODUZIONE writes next to each machine name (MC04 -> 3305)."""
    table = tables.get("produzione")
    if table is None:
        return []
    from calculate import constants
    master = dict(constants.MACHINE_NUMBER_BY_CODE)               # code -> machine number, as Master Data holds it now
    code_col, name_col = table.column("Machine"), table.column("Machine Name")
    if not master or code_col is None or name_col is None:
        return []
    pairs = pd.DataFrame({"code": to_text(table.frame[code_col]).str.replace(r"\.0$", "", regex=True),
                          "name": to_text(table.frame[name_col])})
    pairs = pairs[(pairs["code"].str.isdigit()) & (pairs["name"].str.contains(r"\d"))]
    if pairs.empty:
        return []
    pairs["number"] = pairs["name"].str.extract(r"(\d+)", expand=False).astype(int)
    code_of_number = {number: code for code, number in master.items()}
    items, lines = [], []
    for code, group in pairs.groupby("code"):
        number = int(group["number"].mode().iloc[0])
        known = master.get(int(code))
        if known == number:
            continue
        runs = len(group)
        label = group["name"].mode().iloc[0]
        elsewhere = code_of_number.get(number)
        if known is None:
            says = "no machine has this code"
        else:
            says = f"code {code} is machine {known}"
        where = f"Master Data has machine {number} under code {elsewhere}" if elsewhere is not None else f"Master Data has no machine {number}"
        lines.append(f"PRODUZIONE: {label} = code {code} ({runs} runs); Master Data: {says}; {where}")
        items.append({"Machine (PRODUZIONE)": label, "Code in PRODUZIONE": int(code), "Runs": runs, "Master Data says": says,
                      "Master Data for this machine": where,
                      "Suggested fix": f"In Master Data > Machines set machine {number}'s code to {code}"})
    if not items:
        return []
    return [Finding(
        check="cross.master_data_machine_codes", area=AREA, source="produzione", severity=Severity.MEDIUM, page="Master Data",
        title=f"{len(items)} machine code{'' if len(items) == 1 else 's'} in Master Data differ{'s' if len(items) == 1 else ''} from the "
              f"code{'' if len(items) == 1 else 's'} PRODUZIONE uses",
        detail=("The machine table in Master Data maps each machine code to a machine number; the Machine Timeline and the "
                "queue read machines through it. Where a code in the production report is not the code Master Data holds for "
                "that machine, its batches are not placed on that machine."),
        action="Correct the code in Master Data > Machines (the page is the only place the program reads machine codes from).",
        count=len(items), examples=Examples.of(lines, items),
    )]


CROSS_CHECKS = (check_produzione_vs_dfm, check_uscita_vs_dfm, check_dfm_articles_vs_articoli, check_master_data_machines)
