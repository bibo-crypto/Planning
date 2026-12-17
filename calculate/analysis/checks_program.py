"""Checks across the program's own pages: Situazione, the open orders, the alerts, and the sources they come from.

They read what the program stored (see ``inputs.collect_program_state``) and recompute with the program's own
functions; nothing is written.
"""
from __future__ import annotations

import re
import warnings
from collections import defaultdict

import pandas as pd

from calculate import situazione as situazione_logic
from calculate.analysis.findings import Examples, Finding, Severity
from calculate.analysis.inputs import ProgramState, parse_stamp
from calculate.analysis.readers import to_numbers
from calculate.analysis.settings import AnalysisSettings

AREA = "Between pages"

# what Situazione shows that a Refresh would change when a source moved; days_in_qc only moves with the calendar
_BUSINESS_COLUMNS = ("mc", "bagno", "tinto", "planedate", "data_qualita", "data_uscita", "cq", "consegna", "comment",
                     "new_comment", "rocche", "prezzo", "ritardo_consegna")
_FLAG_COLUMNS = ("custom",)
_TIME_COLUMNS = ("days_in_qc",)
_SITUAZIONE_SOURCES = ("wincoint", "dfm", "data_prod", "copertura", "uscita", "qualita")


def _plain(value) -> str:
    if value is None or value is pd.NaT or (isinstance(value, float) and value != value):
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    return str(value).strip()


def partita_key(value) -> str:
    """A Partita as the program compares them (``156028``, ``156028.0`` and ``156028 `` are the same one)."""
    text = str(value if value is not None else "").strip()
    try:
        number = float(text.replace(",", "."))
        return str(int(number)) if number.is_integer() else str(number)
    except ValueError:
        return text.casefold()


# ----------------------------------------------------------------------------- Situazione vs its sources
def _fresh_situation(state: ProgramState) -> pd.DataFrame | None:
    frames = state.frames
    if "wincoint" not in frames or frames["wincoint"].empty:
        return None
    old_comments = {str(p): str(c or "") for p, c in zip(state.states["partita"], state.states.get("new_comment", ""))} \
        if state.states is not None and not state.states.empty and "new_comment" in state.states.columns else {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return situazione_logic.compute_situation(
            orders_df=frames["wincoint"], dfm_df=frames.get("dfm"), data_prod_df=frames.get("data_prod"),
            copertura_df=frames.get("copertura"), uscita_df=frames.get("uscita"), qualita_df=frames.get("qualita"),
            codes_map=state.codes_map or {}, old_comments=old_comments)


def check_situazione_stale(state: ProgramState, settings: AnalysisSettings) -> list[Finding]:
    """What a Refresh of Situazione would change right now, computed with the program's own function."""
    stored = state.states
    if stored is None or stored.empty or "partita" not in stored.columns:
        return []
    fresh = _fresh_situation(state)
    if fresh is None or fresh.empty:
        return []
    a = fresh.assign(partita=fresh["partita"].astype(str)).set_index("partita")
    b = stored.assign(partita=stored["partita"].astype(str)).set_index("partita")
    common = a.index.intersection(b.index)
    new_partite = sorted(set(a.index) - set(b.index))
    gone = sorted(set(b.index) - set(a.index))

    changed: dict[str, pd.Series] = {}
    for column in (*_BUSINESS_COLUMNS, *_FLAG_COLUMNS, *_TIME_COLUMNS):
        if column in a.columns and column in b.columns:
            left, right = a.loc[common, column].map(_plain), b.loc[common, column].map(_plain)
            different = left != right
            if different.any():
                changed[column] = pd.DataFrame({"stored": right[different], "fresh": left[different]})
    business = {c: d for c, d in changed.items() if c in _BUSINESS_COLUMNS}
    flags = {c: d for c, d in changed.items() if c in _FLAG_COLUMNS}
    if not business and not flags and not new_partite and not gone:
        return []

    built = pd.to_datetime(stored.get("last_seen_at"), errors="coerce").max() if "last_seen_at" in stored.columns else pd.NaT
    uploaded = [t for t in (parse_stamp(state.uploads.get(k, {}).get("uploaded_at")) for k in
                            ("wincoint", "dfm", "produzione", "copertura", "uscita", "qualita")) if t is not None]
    latest = max(uploaded) if uploaded else None
    when = ""
    if not pd.isna(built) and latest is not None and latest > built.to_pydatetime():
        when = (f" Situazione was last built on {built:%d/%m %H:%M}; the newest source was uploaded on "
                f"{latest:%d/%m %H:%M}.")

    lines = []
    for column, table in {**business, **flags}.items():
        first = table.index[0]
        lines.append(f"{column}: {len(table)} Partite (e.g. {first}: '{table.loc[first, 'stored']}' -> '{table.loc[first, 'fresh']}')")
    if new_partite:
        lines.append(f"{len(new_partite)} Partite in the sources are not in Situazione yet (e.g. {new_partite[0]})")
    if gone:
        lines.append(f"{len(gone)} Partite in Situazione are no longer in Wincoint (e.g. {gone[0]})")
    days = changed.get("days_in_qc")
    count = len({p for table in {**business, **flags}.values() for p in table.index}) + len(new_partite) + len(gone)
    refresh = "Press Refresh in Situazione"
    items = [{"Partita": partita, "Column": column, "Stored value": row["stored"], "Value after a Refresh": row["fresh"],
              "Suggested fix": refresh} for column, table in {**business, **flags}.items() for partita, row in table.iterrows()]
    items += [{"Partita": p, "Column": "(whole row)", "Stored value": "(not in Situazione)", "Value after a Refresh": "added",
               "Suggested fix": refresh} for p in new_partite]
    items += [{"Partita": p, "Column": "(whole row)", "Stored value": "in Situazione", "Value after a Refresh": "no longer in Wincoint",
               "Suggested fix": "Check it in the ERP; a Refresh will not show it as an open order"} for p in gone]
    return [Finding(
        check="program.situazione_stale", area=AREA, source="wincoint", page="Situazione",
        severity=Severity.MEDIUM if (business or new_partite or gone) else Severity.LOW,
        title=f"Refreshing Situazione now would change {count} Partite",
        detail=("The stored Situazione was compared with the same calculation run on the sources the program holds now."
                + when + (f" {len(days)} more Partite only gain a day in 'days in QC' with the calendar." if days is not None else "")
                + " What a Refresh would change is listed in the evidence."),
        action="Press Refresh in Situazione so the page, Overview and the notifications show today's state.",
        count=count, examples=Examples.of(lines, items, limit=settings.example_limit + 3),
    )]


# ----------------------------------------------------------------------------- open orders vs sources
def _orders_context(state: ProgramState):
    orders, frames = state.orders, state.frames
    if orders is None or orders.empty or "Partita Col" not in orders.columns:
        return None
    shipped = {partita_key(v) for v in frames["uscita"]["partita"]} if "uscita" in frames else None
    in_wincoint = {partita_key(v) for v in frames["wincoint"]["partita"]} if "wincoint" in frames else None
    frame = orders.copy()
    frame["_key"] = frame["Partita Col"].map(partita_key)
    frame["_due"] = pd.to_datetime(frame.get("Consegna"), errors="coerce")
    return frame, shipped, in_wincoint


def _n(count: int, noun: str) -> str:
    return f"{count:,} {noun}" + ("" if count == 1 else "s")


def _order_item(row, today, fix: str) -> dict:
    due = row["_due"]
    return {"Partita Col": row["Partita Col"], "Cliente": row.get("Cliente", ""), "Articolo": row.get("Articolo", ""),
            "Consegna": f"{due:%Y-%m-%d}" if pd.notna(due) else "",
            "Days past delivery": (today - due).days if pd.notna(due) and due < today else "", "Suggested fix": fix}


def _order_evidence(rows: pd.DataFrame, today, fix: str, show_lateness: bool = True) -> Examples:
    rows = rows.sort_values("_due")
    return Examples.of([_order_line(r, today, show_lateness) for _, r in rows.iterrows()],
                       [_order_item(r, today, fix) for _, r in rows.iterrows()])


def _order_line(row, today, show_lateness: bool = True) -> str:
    text = f"Partita {row['Partita Col']}, {row.get('Cliente', '')}, {row.get('Articolo', '')}"
    if pd.isna(row["_due"]):
        return text
    text += f", delivery {row['_due']:%d/%m/%Y}"
    if show_lateness and row["_due"] < today:
        text += f", {(today - row['_due']).days} days past delivery"
    return text


def check_open_orders(state: ProgramState, settings: AnalysisSettings) -> list[Finding]:
    context = _orders_context(state)
    if context is None:
        return []
    frame, shipped, in_wincoint = context
    today = pd.Timestamp(settings.now).normalize()
    findings = []
    total = len(frame)

    if shipped is not None:
        done = frame[frame["_key"].isin(shipped)]
        if len(done):
            gone = int((~done["_key"].isin(in_wincoint)).sum()) if in_wincoint is not None else None
            findings.append(Finding(
                check="program.orders_shipped_still_open", area=AREA, page="",
                severity=Severity.MEDIUM if len(done) / total >= 0.25 else Severity.LOW,
                title=f"{len(done)} of {_n(total, 'open order')} already shipped ({len(done) / total:.0%})",
                detail=("Their Partita is in Uscita (the same test 'Delete Shipped Colors' uses), so they are finished, but they stay "
                        "in the open list until that action is run." + (f" {gone} of them are also gone from Wincoint." if gone is not None else "")
                        + " Every count or list taken from the open orders includes them."),
                action="In Shared Orders run 'Delete Shipped Colors': it archives them (the history keeps them).",
                count=len(done), source="uscita",
                examples=_order_evidence(done, today, "Run 'Delete Shipped Colors' in Shared Orders (it archives them)", show_lateness=False),
            ))
        pending = frame[~frame["_key"].isin(shipped)]
    else:
        pending = frame

    if in_wincoint is not None:
        vanished = pending[~pending["_key"].isin(in_wincoint)]
        if len(vanished):
            findings.append(Finding(
                check="program.orders_vanished", area=AREA, severity=Severity.MEDIUM, source="wincoint",
                title=f"{_n(len(vanished), 'open order')} not shipped but no longer in Wincoint",
                detail=("The order is not in the current Wincoint export and its Partita has not left in Uscita: it was cancelled, "
                        "closed in the ERP without shipping, or is missing from the export."),
                action="Check these in the ERP; archive them if they were cancelled.",
                count=len(vanished),
                examples=_order_evidence(vanished, today, "Check it in the ERP; archive the order if it was cancelled"),
            ))
    late = pending[pending["_due"] < today].sort_values("_due")
    if len(late):
        findings.append(Finding(
            check="program.orders_late", area="Decisions", severity=Severity.MEDIUM, source="wincoint",
            title=f"{len(late)} of {len(pending)} orders still to ship {'is' if len(late) == 1 else 'are'} past the delivery date",
            detail=("Orders that are not shipped yet and whose delivery date has passed. The shipped orders are not counted; "
                    f"the oldest is {(today - late.iloc[0]['_due']).days} days late."),
            action="Plan these first, or confirm a new delivery date with the customer.",
            count=len(late),
            examples=_order_evidence(late, today, "Plan it first, or confirm a new delivery date with the customer"),
        ))
    return findings


# ----------------------------------------------------------------------------- alerts
_ARTICLE = re.compile(r"Articolo\s+([A-Z]\d{5,}[A-Z]?)")
_COLOR = re.compile(r"color code\s+(\w+)")


def check_alerts_sharing_a_cause(state: ProgramState, settings: AnalysisSettings) -> list[Finding]:
    """Several open alerts about the same article are one problem (a missing price, a missing category), not several."""
    by_article: dict[str, list[dict]] = defaultdict(list)
    for item in state.notifications:
        if item.get("resolved") or item.get("status") in ("resolved", "dismissed"):
            continue
        match = _ARTICLE.search(str(item.get("message", "")))
        if match:
            by_article[match.group(1)].append(item)
    findings = []
    for article, items in sorted(by_article.items(), key=lambda kv: -len(kv[1])):
        if len(items) < 3:
            continue
        colors = sorted({m.group(1) for i in items if (m := _COLOR.search(str(i.get("message", ""))))})
        titles = sorted({str(i.get("title", "")) for i in items})
        findings.append(Finding(
            check=f"program.alerts_one_article.{article}", area=AREA, severity=Severity.MEDIUM,
            page=str(items[0].get("page", "")),
            title=f"{len(items)} open alerts are about article {article}",
            detail=(f"Alert types: {', '.join(titles)}." + (f" Colour codes: {', '.join(colors)}." if colors else "")
                    + " Alerts that name the same article usually share one cause (a price or category missing for that article), "
                      "so fixing it once clears them together."),
            action=f"Fix the data for {article} (price list / category) and the alerts clear on the next refresh.",
            count=len(items),
            examples=Examples.of([str(i.get("message", ""))[:110] for i in items],
                                 [{"Article": article, "Title": i.get("title", ""), "Message": i.get("message", ""),
                                   "Page": i.get("page", ""), "Created": str(i.get("created_at", ""))[:16],
                                   "Suggested fix": f"Fix the data for {article} (price list / category)"} for i in items]),
        ))
    return findings


# ----------------------------------------------------------------------------- orders waiting for yarn
def _is_elvy(client) -> bool:
    """The program's own ELVY test: their delivery date is calculated, the order's Consegna is not a commitment."""
    text = str(client or "").strip().upper()
    text = text[:-2] if text.endswith(".0") else text
    return text in situazione_logic.ELVY_CLIENT_CODES or "ELVY" in text


def check_yarn_waiting(state: ProgramState, settings: AnalysisSettings) -> list[Finding]:
    """Orders Situazione shows as 'Filato' (waiting for yarn), ranked by what they hold up."""
    states = state.states
    needed = {"partita", "new_comment", "data", "consegna", "rocche", "articolo", "cliente"}
    if states is None or states.empty or not needed <= set(states.columns):
        return []
    waiting = states[states["new_comment"].fillna("").astype(str).str.strip() == "Filato"].copy()
    if waiting.empty:
        return []
    today = pd.Timestamp(settings.now).normalize()
    waiting["_wait"] = (today - pd.to_datetime(waiting["data"], errors="coerce")).dt.days
    due = pd.to_datetime(waiting["consegna"], errors="coerce")
    comparable = ~waiting["cliente"].map(_is_elvy) & due.notna()
    waiting["_late"] = comparable & (due < today)
    waiting["_soon"] = comparable & (due >= today) & (due <= today + pd.Timedelta(days=settings.soon_days))
    waiting["_rocche"] = to_numbers(waiting["rocche"]).fillna(0)
    waiting["count_title"] = waiting["titolo"].fillna("").astype(str) if "titolo" in waiting.columns else ""

    groups = (waiting.groupby(["articolo", "count_title"]).agg(
        orders=("partita", "size"), rocche=("_rocche", "sum"), late=("_late", "sum"), soon=("_soon", "sum"),
        oldest=("_wait", "max")).reset_index().sort_values(["late", "soon", "rocche"], ascending=False))
    group_lines = [f"{row.articolo} ({row.count_title}): {int(row.orders)} order{'' if row.orders == 1 else 's'}, {row.rocche:,.0f} rocche"
                   f" — {int(row.late)} past delivery, {int(row.soon)} due soon, oldest wait {row.oldest:.0f} days"
                   for row in groups.itertuples()]
    rank = {(row.articolo, row.count_title): n for n, row in enumerate(groups.itertuples())}
    waiting["_rank"] = [rank[(a, t)] for a, t in zip(waiting["articolo"], waiting["count_title"])]
    waiting["_due"] = due
    items = []
    for _, row in waiting.sort_values(["_rank", "_due"]).iterrows():
        elvy_row = _is_elvy(row["cliente"])
        status = ("ELVY: delivery date is calculated" if elvy_row else "Past delivery" if row["_late"]
                  else f"Due within {settings.soon_days} days" if row["_soon"] else "Later")
        items.append({
            "Articolo": row["articolo"], "Titolo": row["count_title"], "Partita": row["partita"], "Cliente": row["cliente"],
            "Rocche": row["_rocche"], "Order date": f"{pd.to_datetime(row['data'], errors='coerce'):%Y-%m-%d}" if pd.notna(pd.to_datetime(row["data"], errors="coerce")) else "",
            "Consegna": f"{row['_due']:%Y-%m-%d}" if pd.notna(row["_due"]) else "", "Days waiting": row["_wait"],
            "Status": status, "Suggested fix": "Chase the yarn for this article" + (" first" if row["_late"] or row["_soon"] else "")})
    late, soon, total = int(waiting["_late"].sum()), int(waiting["_soon"].sum()), len(waiting)
    elvy = int(waiting["cliente"].map(_is_elvy).sum())
    wait = waiting["_wait"].dropna()
    detail = (f"Orders Situazione shows as 'Filato': the yarn they need has not arrived. Median wait {wait.median():.0f} days, "
              f"the oldest {wait.max():.0f} days. Delivery is judged on the order's Consegna." if len(wait) else
              "Orders Situazione shows as 'Filato': the yarn they need has not arrived.")
    if elvy:
        detail += (f" {elvy} ELVY order{' is' if elvy == 1 else 's are'} not judged: "
                   "their delivery date is calculated, not the Consegna.")
    detail += " Whether yarn has arrived for any of them is what Filato Disponibile and its alerts say."
    return [Finding(
        check="decision.yarn_waiting", area="Decisions", source="wincoint", page="Situazione",
        severity=Severity.MEDIUM if late else Severity.LOW,
        title=f"{total} orders wait for yarn; {late} are past their delivery date and {soon} are due within {settings.soon_days} days",
        detail=detail,
        action="Chase the yarn for the articles at the top of the evidence first: they hold up the orders that are late or about to be.",
        count=total,
        examples=Examples.of(group_lines, items, limit=settings.example_limit + 2),
    )]


PROGRAM_CHECKS = (check_situazione_stale, check_open_orders, check_alerts_sharing_a_cause, check_yarn_waiting)
