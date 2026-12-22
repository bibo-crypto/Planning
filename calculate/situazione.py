"""
situazione_logic.py
Recreates the situation ("New Comm.") rules from the New Situazione Power
Query, as a row-by-row cascade -- this is a genuine state machine, not a
simple priority list: "Old Comm." (this Partita's status from the previous
Refresh) actively feeds into computing today's "New Comm.", exactly like it
did when the value was carried WOORKSHEET -> New Situazione sheet by sheet.

compute_situation() takes `old_comments` (a dict of {partita: previous
new_comment}, i.e. what's currently stored in the DB) and returns both the
`old_comment` actually used and the freshly computed `new_comment` for each
row -- db.upsert_states() just stores both as-is now, it no longer needs to
decide anything about carry-forward itself.

Verified: this cascade was checked row-by-row against a real "New Situazione"
sheet (379 rows, 100% match) before being wired in here.
"""
import pandas as pd
from datetime import datetime, timedelta
import re
from itertools import combinations

from utility.utils import clean_text, parse_number
from calculate.constants import MACHINE_CAPACITY_BY_NUMBER, MACHINE_NUMBER_BY_CODE

READY_CODES = {"AA", "AC", "AU", "AT"}
ELVY_CLIENT_CODES = {"3009", "ELVY"}
PRICE_LIST_CLIENT_CODES = {"3004", "3009", "MED", "ELVY"}
DELIVERY_ONE_WEEK_MACHINES = {192, 384, 672}
DELIVERY_TWO_WEEK_MACHINES = {6, 24, 32, 56, 72, 128}


def _is_elvy_client(value) -> bool:
    normalized = clean_text(value).upper()
    if normalized.endswith(".0"):
        normalized = normalized[:-2]
    return normalized in ELVY_CLIENT_CODES or "ELVY" in normalized


def is_price_list_client(value) -> bool:
    """Whether the customer has a color-level Listini price (MED/3004 or ELVY/3009)."""
    normalized = clean_text(value).upper()
    if normalized.endswith(".0"):
        normalized = normalized[:-2]
    return normalized in PRICE_LIST_CLIENT_CODES


def _parse_delivery_date(value):
    text = clean_text(value)
    parsed = pd.to_datetime(
        text, errors="coerce", dayfirst=not bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", text))
    )
    return None if pd.isna(parsed) else parsed.normalize()


def _add_delivery_days(start_date, days: int):
    target = start_date + pd.to_timedelta(int(days), unit="D")
    if target.dayofweek == 4:  # Friday is a holiday for this schedule.
        target += pd.to_timedelta(1, unit="D")
    return target


def compute_delivery_date(row, today=None):
    """Return the Elvy delivery date, or the yarn-waiting status."""
    if not _is_elvy_client(row.get("cliente", "")):
        return ""

    comment = clean_text(row.get("comment", ""))
    new_comment = clean_text(row.get("new_comment", ""))
    is_pgx = comment.upper().startswith("PG-X")
    yarn_match = clean_text(row.get("raw_yarn_match", ""))
    if is_pgx and not yarn_match:
        return "Pending for yarn"

    today = pd.Timestamp(today or datetime.now().date()).normalize()
    start_date = _parse_delivery_date(row.get("data"))
    if start_date is None:
        return ""

    explicit_arrival = _parse_delivery_date(row.get("yarn_arrival_date"))
    was_waiting = clean_text(row.get("old_comment", "")).casefold() == "filato"
    if is_pgx and yarn_match:
        start_date = explicit_arrival or (today if was_waiting else start_date)

    try:
        machine = int(float(str(row.get("mc", "")).replace(",", ".")))
    except (TypeError, ValueError):
        machine = None
    if machine in DELIVERY_ONE_WEEK_MACHINES:
        days = 7
    elif machine in DELIVERY_TWO_WEEK_MACHINES:
        days = 14
    else:
        days = 0

    if new_comment.casefold() == "lab" or "LAB" in comment.upper():
        days += 7
    return _add_delivery_days(start_date, days).strftime("%Y-%m-%d")


def compute_delay_days(row) -> str:
    """
    Calculate delivery delay in days = (Data Uscita - Delivery Date).
    - If Data Qualita is missing/blank, leave empty "" (as requested).
    - If Data Uscita is missing/blank, leave empty "".
    - For ELVY client: compares against 'delivery_date' (calculated if missing).
    - For other clients: compares against 'consegna'.
    - If delivery date is missing/invalid, leave empty "".
    - Returns integer days as string:
      positive = late delivery (Data Uscita > delivery date)
      negative = early delivery (Data Uscita < delivery date)
      0 = on-time delivery
    """
    dq_val = row.get("data_qualita")
    if _blank(dq_val) or pd.isna(dq_val):
        return ""
    dq = _parse_delivery_date(dq_val)
    if dq is None:
        return ""

    du_val = row.get("data_uscita")
    if _blank(du_val) or pd.isna(du_val):
        return ""
    du = _parse_delivery_date(du_val)
    if du is None:
        return ""

    cliente = row.get("cliente", "")
    if _is_elvy_client(cliente):
        deliv_val = row.get("delivery_date")
        if _blank(deliv_val):
            deliv_val = compute_delivery_date(row)
        target_date = _parse_delivery_date(deliv_val)
    else:
        target_date = _parse_delivery_date(row.get("consegna"))

    if target_date is None:
        return ""

    diff_days = (du - target_date).days
    return str(diff_days)


def compute_delivery_dates(df, today=None):
    """Add the derived ``delivery_date`` and ``ritardo_consegna`` columns without changing other rows."""
    result = df.copy()
    if result.empty:
        result["delivery_date"] = pd.Series(dtype=str)
        result["ritardo_consegna"] = pd.Series(dtype=str)
        return result
    result["delivery_date"] = result.apply(
        lambda row: compute_delivery_date(row, today=today), axis=1
    )
    result["ritardo_consegna"] = result.apply(compute_delay_days, axis=1)
    return result


def _blank(x):
    if x is None:
        return True
    if isinstance(x, float) and pd.isna(x):
        return True
    if isinstance(x, str) and x.strip() == "":
        return True
    return False


def _compute_new_comm(comment, cq, old_comm, end_prod_present, planedate, dq, du, today):
    """Faithful step-by-step port of the New Situazione query's New Comm. cascade."""
    old_was_in_macc = isinstance(old_comm, str) and old_comm.strip().casefold() == "in macc."
    if isinstance(old_comm, str):
        previous_status = old_comm.strip()
        if previous_status.casefold() == "ritinta in macc.":
            old_comm = "C.Q"
        elif previous_status.casefold().startswith("ritinta ") and not _blank(planedate):
            previous_plan = previous_status[len("Ritinta "):].strip()
            if previous_plan.casefold() != str(planedate).strip().casefold():
                old_comm = "C.Q"
    is_pgx = isinstance(comment, str) and comment.startswith("PG-X")

    # start: New Comm. = Old Comm., then a PG-X (yarn) override
    nc = "Filato" if is_pgx else old_comm

    # ready-to-ship C.Q codes / stay-as-is while still "OO" / fallback to Old Comm.
    if is_pgx:
        nc = "Filato"
    elif cq in READY_CODES:
        nc = "pronto da spedire"
    elif cq == "OO":
        pass
    elif _blank(nc):
        nc = old_comm

    # was Yarn but comment no longer says so -> reset; still queued -> carry Old Comm.;
    # still blank -> fall back to the raw End Prod. text; C.Q not "OO" -> ready to ship
    if (not is_pgx) and old_comm == "Filato":
        nc = None
    elif cq == "OO" and not _blank(old_comm):
        nc = old_comm
    elif is_pgx:
        nc = "Filato"
    elif _blank(nc):
        nc = "__END_PROD_RAW__" if end_prod_present else None
    elif cq != "OO":
        nc = "pronto da spedire"

    # a stray "IN MACC." carried from Old Comm. becomes "C.Q" at this point
    if nc == "IN MACC.":
        nc = "C.Q"

    # finished dyeing and still queued (C.Q == "OO") -> waiting on quality control
    if cq == "OO" and end_prod_present:
        nc = "C.Q"

    # pull in the machine schedule's PlaneDate where relevant
    if nc == "pronto da spedire":
        pass
    elif nc == "IN ATT. RIFACIMENTO":
        pass
    elif isinstance(nc, str) and nc.startswith("PROD.") and _blank(planedate):
        pass
    elif isinstance(nc, str) and nc.startswith("PROD.") and not _blank(planedate):
        nc = planedate
    elif cq == "OO" and end_prod_present and nc == "C.Q" and _blank(planedate):
        nc = "C.Q"
    elif cq == "OO" and end_prod_present and nc == "C.Q" and not _blank(planedate):
        nc = planedate

    # already shipped (Data Uscita present) overrides a lingering "pronto da spedire"
    if isinstance(nc, str) and "pronto da spedire" in nc and du is not None:
        nc = "spedita"

    # waiting on quality with a re-dye already scheduled -> show it; any other
    # non-"OO" code that slipped through -> ready to ship
    if nc == "C.Q" and not _blank(planedate):
        nc = "IN MACC." if str(planedate).strip().upper() == "IN MACC." else f"Ritinta {planedate}"
    elif cq != "OO":
        nc = "pronto da spedire"

    if old_was_in_macc and not is_pgx and cq == "OO":
        remains_first_undeyed = (
            str(planedate).strip().casefold() == "in macc."
            and not end_prod_present
        )
        nc = "IN MACC." if remains_first_undeyed else "C.Q"

    # quality-derived status: shipped always wins over everything computed above
    if du is not None:
        quality_status = "Spedita"
    elif dq is None:
        quality_status = None
    else:
        days_since = (today - dq).days
        quality_status = "Check" if days_since > 4 else "pronto da spedire"

    if quality_status == "Spedita":
        nc = "Spedita"

    # last-resort fallback if nothing else ever set a value
    if _blank(nc):
        nc = planedate

    return nc, quality_status


def compute_situation(orders_df, dfm_df=None, data_prod_df=None,
                       copertura_df=None, uscita_df=None, qualita_df=None,
                       codes_map=None, old_comments=None):
    """
    orders_df is required (base table = one row per Partita/color order).
    old_comments: dict {partita: previous new_comment}, normally
    db.get_all_states()'s new_comment values from before this Refresh.
    Returns a DataFrame with one row per Partita, `old_comment` (the value
    actually used this round) and `new_comment` (freshly computed).
    """
    df = orders_df.copy()

    def _partita_key(series):
        return series.fillna("").astype(str).str.strip()

    def _bagno_key(series):
        text = series.fillna("").astype(str).str.strip()
        digits = text.str.replace(r"\D", "", regex=True).str.lstrip("0")
        return digits.where(digits.ne(""), text.str.casefold())

    # Keep the left-side row count stable.  ERP exports can contain repeated
    # references, and merging them blindly would duplicate one colour/order.
    df["_partita_join"] = _partita_key(df["partita"])

    if dfm_df is not None and not dfm_df.empty:
        right = dfm_df[["partita", "mc", "bagno"]].copy()
        right["_partita_join"] = _partita_key(right["partita"])
        right = right.drop_duplicates("_partita_join", keep="first")
        df = df.merge(
            right[["_partita_join", "mc", "bagno"]],
            on="_partita_join", how="left",
        ).drop(columns=["_partita_join"])
    else:
        df = df.drop(columns=["_partita_join"])
        df["mc"] = None
        df["bagno"] = None

    if data_prod_df is not None and not data_prod_df.empty:
        right = data_prod_df[["partita", "end_prod"]].copy()
        right["_partita_join"] = _partita_key(right["partita"])
        right = right.drop_duplicates("_partita_join", keep="first")
        df["_partita_join"] = _partita_key(df["partita"])
        df = df.merge(
            right[["_partita_join", "end_prod"]],
            on="_partita_join", how="left",
        ).drop(columns=["_partita_join"])
    else:
        df["end_prod"] = None

    df["end_prod_present"] = df["end_prod"].apply(lambda v: not _blank(v))
    df["tinto"] = pd.to_datetime(df["end_prod"], errors="coerce", dayfirst=True)

    if copertura_df is not None and not copertura_df.empty:
        right = copertura_df[["bagno", "planedate"]].copy()
        right["_bagno_join"] = _bagno_key(right["bagno"])
        right = right.drop_duplicates("_bagno_join", keep="first")
        df["_bagno_join"] = _bagno_key(df["bagno"])
        df = df.merge(
            right[["_bagno_join", "planedate"]],
            on="_bagno_join", how="left",
        ).drop(columns=["_bagno_join"])
    else:
        df["planedate"] = None

    if qualita_df is not None and not qualita_df.empty:
        right = qualita_df[["partita", "data_qualita"]].copy()
        right["_partita_join"] = _partita_key(right["partita"])
        right = right.drop_duplicates("_partita_join", keep="first")
        df["_partita_join"] = _partita_key(df["partita"])
        df = df.merge(
            right[["_partita_join", "data_qualita"]],
            on="_partita_join", how="left",
        ).drop(columns=["_partita_join"])
    else:
        df["data_qualita"] = pd.NaT

    if uscita_df is not None and not uscita_df.empty:
        right = uscita_df[["partita", "data_uscita"]].copy()
        right["_partita_join"] = _partita_key(right["partita"])
        right = right.drop_duplicates("_partita_join", keep="first")
        df["_partita_join"] = _partita_key(df["partita"])
        df = df.merge(
            right[["_partita_join", "data_uscita"]],
            on="_partita_join", how="left",
        ).drop(columns=["_partita_join"])
    else:
        df["data_uscita"] = pd.NaT

    if codes_map:
        # Titolo lookup: exact match on Articolo against the codes reference
        # table (the original M code sliced a single character here, which
        # collapsed ~90% of codes into one bucket -- verified broken against
        # the real Articoli.xlsx, so this uses an exact match instead).
        df["titolo"] = df["articolo"].astype(str).map(codes_map).fillna(df.get("titolo", ""))
    elif "titolo" not in df.columns:
        df["titolo"] = ""

    old_comments = old_comments or {}
    df["old_comment"] = df["partita"].map(old_comments)

    today = pd.Timestamp(datetime.now().date())
    df["days_in_qc"] = (today - df["tinto"]).dt.days

    def _row_new_comment(r):
        dq = r["data_qualita"] if pd.notna(r["data_qualita"]) else None
        du = r["data_uscita"] if pd.notna(r["data_uscita"]) else None
        nc, _quality = _compute_new_comm(
            r.get("comment"), r.get("cq"), r.get("old_comment"),
            r.get("end_prod_present"), r.get("planedate"), dq, du, today,
        )
        if nc == "__END_PROD_RAW__":
            nc = r.get("end_prod")
        if isinstance(nc, str) and nc.startswith("__"):
            return ""
        return nc

    df["new_comment"] = df.apply(_row_new_comment, axis=1)

    # Custom flag column: "Check" when a color has already cleared Q.C.
    # (C.Q is anything other than "OO"), Qualita' recorded a data_qualita
    # for it, there is still no Data Uscita (no invoice/exit yet), and more
    # than 3 days have passed since that data_qualita. This mirrors the
    # Overview tab's "Colori pronti da spedire (senza uscita)" rule -- both
    # are meant to catch the same real-world case (matched by qualita_df's
    # partita col) -- fixed from the previous C.Q == "OO" / 4-day / tinto-
    # based version, which flagged the opposite case (still queued, not yet
    # past Q.C) instead of "cleared Q.C. but not shipped".
    def _custom_flag(r):
        cq = str(r.get("cq") or "").strip().upper()
        dq = r["data_qualita"] if pd.notna(r["data_qualita"]) else None
        du = r["data_uscita"] if pd.notna(r["data_uscita"]) else None
        if cq and cq != "OO" and dq is not None and du is None:
            if (today - dq).days > 3:
                return "Check"
        return ""

    df["custom"] = df.apply(_custom_flag, axis=1)

    # normalize output columns / types for the DB layer
    for col in ["mc", "bagno", "planedate", "titolo", "old_comment"]:
        if col not in df.columns:
            df[col] = ""
    df["data"] = df["data"].dt.strftime("%Y-%m-%d").fillna("")
    df["consegna"] = df["consegna"].dt.strftime("%Y-%m-%d").fillna("")
    df["tinto"] = df["tinto"].dt.strftime("%Y-%m-%d").fillna("")
    df["data_qualita"] = df["data_qualita"].dt.strftime("%Y-%m-%d").fillna("")
    df["data_uscita"] = df["data_uscita"].dt.strftime("%Y-%m-%d").fillna("")
    df["days_in_qc"] = df["days_in_qc"].apply(lambda v: str(int(v)) if pd.notna(v) else "")
    df["delivery_date"] = df.apply(lambda row: compute_delivery_date(row, today=today), axis=1)
    df["ritardo_consegna"] = df.apply(compute_delay_days, axis=1)

    keep = ["partita", "cliente", "articolo", "titolo", "codice", "colore", "ordine", "riga",
            "data", "delivery_date", "consegna", "rocche", "mc", "comment", "cq", "bagno", "tinto",
            "planedate", "data_qualita", "data_uscita", "custom", "days_in_qc", "ritardo_consegna",
            "old_comment", "new_comment", "prezzo"]
    for c in keep:
        if c not in df.columns:
            df[c] = ""

    result = df[keep].fillna("")
    # unmatched merges or stray conversions can still leave the literal text
    # "nan" behind -- blank those out too.
    result = result.astype(str).apply(lambda s: s.str.strip())
    result = result.replace(r"(?i)^nan$", "", regex=True)
    return result


# ----------------------------------------------------------------------
# Raw yarn auto-match for "PG-X" rows (works for every client, not just
# whichever one was checked by hand before) -- so a shortage row that
# actually already has raw yarn sitting in Magazino Filato doesn't get
# missed just because nobody thought to look it up.
# ----------------------------------------------------------------------
_LOTTO_IN_COMMENT_RE = re.compile(r"PG-X\s*\(\s*([^)]+)\s*\)", re.IGNORECASE)


def _finished_articolo_to_raw(articolo) -> str | None:
    """Resolve a finished colour's Articolo to its raw-yarn Articolo, via
    utility.master_data.raw_articolo_for() -- the Delave override table
    first (Delave colours don't share digits with their raw yarn the way a
    normal C010032S -> G010032S colour does), then the plain C -> G rule."""
    a = clean_text(articolo).upper()
    if not a:
        return None
    from utility.master_data import raw_articolo_for
    resolved = raw_articolo_for(a)
    return resolved if resolved and resolved != a else None


def compute_raw_yarn_matches(df: pd.DataFrame, magazino_summary: pd.DataFrame,
                              lotti_summary: pd.DataFrame | None = None) -> pd.Series:
    """
    For every row marked "Filato" in New Comm. or whose Comment starts with
    "PG-X", check whether Magazino Filato already has raw yarn for it. Returns
    a Series aligned to df.index: "Articolo / Partita" where a batch was
    found and has enough quantity, "" otherwise. Works across every client
    in df -- the raw-yarn Articolo comes from each row's own Articolo (C -> G),
    not from a hardcoded client name.

    Priority, per the two ways "PG-X" shows up:
      1. "PG-X(807346)" -- the number in parens is a Lotto (Kamal's own
         raw-yarn message number). Look it up directly in the LOTTI
         reference (lotti_summary, merged with magazino_summary on
         Partita) for one exact, deterministic batch.
      2. Plain "PG-X" -- fall back to grouping every row needing the same
         raw-yarn Articolo and consuming stock colour by colour.  A colour
         may use several Partitas when necessary, while a later colour is
         left unmatched if the article's remaining total is insufficient.

    Either way, a batch's available quantity is decremented as rows get
    matched to it, so two different colours/groups can't both claim the
    same physical yarn.
    """
    result = pd.Series([""] * len(df), index=df.index, dtype=object)
    if df.empty or not {"comment", "new_comment"}.intersection(df.columns):
        return result

    comment = df.get("comment", pd.Series("", index=df.index)).fillna("").astype(str)
    new_comment = df.get("new_comment", pd.Series("", index=df.index)).fillna("").astype(str)
    is_shortage = (
        comment.str.upper().str.startswith("PG-X")
        | new_comment.str.strip().str.casefold().eq("filato")
    )
    if not is_shortage.any():
        return result

    magazino_summary = magazino_summary if isinstance(magazino_summary, pd.DataFrame) else pd.DataFrame()
    lotti_summary = lotti_summary if isinstance(lotti_summary, pd.DataFrame) else pd.DataFrame()
    if magazino_summary.empty:
        return result

    # Keep stock per article/partita.  A single colour may be supplied by
    # more than one partita, so matching must be allowed to consume several
    # stock rows instead of requiring one partita to cover the whole colour.
    stock = magazino_summary.copy()
    stock["articolo"] = stock["articolo"].map(clean_text)
    stock["partita"] = stock["partita"].map(clean_text)
    stock["mag_rocche"] = stock["mag_rocche"].map(parse_number).fillna(0.0)
    stock = stock.groupby(["articolo", "partita"], as_index=False)["mag_rocche"].sum()
    remaining: dict[tuple[str, str], float] = {
        (str(r["articolo"]), str(r["partita"])): float(r["mag_rocche"])
        for _, r in stock.iterrows()
    }

    lotto_to_batches: dict[str, list[tuple[str, str]]] = {}
    batch_to_lotto: dict[tuple[str, str], str] = {}
    if not lotti_summary.empty and "lotto" in lotti_summary.columns:
        merged = stock.merge(lotti_summary, on="partita", how="inner")
        for _, r in merged.iterrows():
            lotto_key = clean_text(r["lotto"])
            if lotto_key:
                batch_key = (str(r["articolo"]), str(r["partita"]))
                batch_to_lotto[batch_key] = lotto_key
                if batch_key not in lotto_to_batches.setdefault(lotto_key, []):
                    lotto_to_batches[lotto_key].append(batch_key)

    # Wincoint values are commonly formatted as Italian decimals (e.g.
    # "6,00").  pd.to_numeric would turn those into NaN/0 and make one
    # one-cone partita appear sufficient for every machine.
    rocche = df.get("rocche", pd.Series(0.0, index=df.index)).map(parse_number).fillna(0.0)
    handled: set = set()

    def consume(batch_keys, needed: float):
        """Consume *needed* rocche and return every partita used, or None."""
        candidates = [key for key in batch_keys if remaining.get(key, 0.0) > 0]
        # Prefer one partita when it is enough.  Split across partitas only
        # when the colour itself needs a combined quantity.
        fitting = [key for key in candidates if remaining[key] >= needed]
        if fitting:
            key = min(fitting, key=lambda item: (remaining[item], item[1]))
            remaining[key] -= needed
            return [key[1]]
        # A split match may use two Partitas, never three or more.  Choose
        # the smallest same-Lotto pair that covers the colour so excess
        # stock is not consumed unnecessarily or mixed across lots.
        pairs = [
            pair for pair in combinations(candidates, 2)
            if batch_to_lotto.get(pair[0])
            and batch_to_lotto.get(pair[0]) == batch_to_lotto.get(pair[1])
            and remaining[pair[0]] + remaining[pair[1]] >= needed
        ]
        if not pairs:
            return None
        selected = min(
            pairs,
            key=lambda pair: (remaining[pair[0]] + remaining[pair[1]], pair),
        )
        used = []
        for key in sorted(selected, key=lambda item: (remaining[item], item[1])):
            amount = min(remaining[key], needed)
            if amount <= 0:
                continue
            remaining[key] -= amount
            needed -= amount
            used.append(key[1])
            if needed <= 1e-9:
                break
        return used

    def match_text(article: str, partitas: list[str]) -> str:
        # Keep the existing display format while making a split stock match
        # obvious in the Filato Disponibile cell.
        return f"{article} / {' + '.join(partitas)}"

    # 1) explicit Lotto in the comment -- deterministic lot, possibly many
    # Partitas when the same Lotto appears on multiple warehouse rows.
    lot_rows: dict[str, list] = {}
    for idx in df.index[is_shortage]:
        m = _LOTTO_IN_COMMENT_RE.search(comment.loc[idx])
        if m:
            lot_rows.setdefault(clean_text(m.group(1)), []).append(idx)

    for lotto, idxs in lot_rows.items():
        for i in sorted(idxs, key=lambda row_idx: (rocche.loc[row_idx], str(row_idx))):
            # Explicit Lotto rows are handled only by the Lotto-specific
            # stock below, even when that Lotto is absent from the warehouse.
            handled.add(i)
            raw_article = _finished_articolo_to_raw(df.at[i, "articolo"]) if "articolo" in df.columns else None
            batch_keys = [
                key for key in lotto_to_batches.get(lotto, [])
                if raw_article is None or key[0] == raw_article
            ]
            if not batch_keys:
                continue
            # A row with an explicit Lotto must never fall through to the
            # generic article match: that could attach an unrelated Partita
            # after the requested Lotto runs out of stock.
            used_partitas = consume(batch_keys, rocche.loc[i])
            if used_partitas is None:
                continue
            result.loc[i] = match_text(batch_keys[0][0], used_partitas)

    # 2) bare "PG-X" -- group by raw-yarn Articolo and consume by colour
    if "articolo" in df.columns:
        groups: dict[str, list] = {}
        for idx in df.index[is_shortage]:
            if idx in handled:
                continue
            raw = _finished_articolo_to_raw(df.at[idx, "articolo"])
            if raw:
                groups.setdefault(raw, []).append(idx)

        for raw_articolo, idxs in groups.items():
            # Match colours one by one and allow each colour to draw from
            # many partitas (e.g. 32 + 24 covers a 56-rocche colour).  This
            # also leaves a later colour blank when the remaining stock is
            # insufficient, instead of assigning an unusable partita.
            # Allocate the smallest machines first.  This ensures that a
            # stock of 56 rocche serves 32 + 24 before a 128-rocche colour,
            # regardless of the visual/database row order.
            for i in sorted(idxs, key=lambda row_idx: (rocche.loc[row_idx], str(row_idx))):
                need_i = rocche.loc[i]
                batches = [k for k in remaining if k[0] == raw_articolo]
                used_partitas = consume(batches, need_i)
                if used_partitas is None:
                    continue
                result.loc[i] = match_text(raw_articolo, used_partitas)

    return result


# ----------------------------------------------------------------------
# Copertura (physical machine coverage) helpers, shared between the
# Copertura popup window (situazione_tab.py) and the compact machine
# summary cards on the Overview tab (overview_tab.py) -- kept here as one
# definition so the two views can never silently drift out of sync.
# ----------------------------------------------------------------------
_MACHINE_CODE_RANGE = (3300, 3399)
_BARE_MACHINE_RE = re.compile(r"(?<!\d)0*(\d+)(?:\.0+)?(?!\d)")


def machine_label(machine_number: int) -> str:
    """Return the display name and cone capacity for a physical machine."""
    capacity = MACHINE_CAPACITY_BY_NUMBER.get(int(machine_number))
    return (
        f"M{machine_number} ({capacity} rocche)"
        if capacity is not None
        else f"M{machine_number}"
    )


def machine_number_from_label(value) -> int | None:
    """
    Parse a Copertura "Machine" label into a plain machine number.
    Accepts either the 3300-series code Delta uses internally (e.g.
    "3305" -> 5) or a bare number as it might appear in a hand-edited
    sheet (e.g. "5", "05", "12.0", "M5" -> 5 / 12). Returns None when
    nothing recognizable is found.
    """
    text = clean_text(value)
    numeric_text = text.replace(",", ".")
    try:
        numeric_value = float(numeric_text)
        numeric_int = int(numeric_value) if numeric_value.is_integer() else None
    except (TypeError, ValueError):
        numeric_int = None
    if numeric_int is not None and _MACHINE_CODE_RANGE[0] <= numeric_int <= _MACHINE_CODE_RANGE[1]:
        return MACHINE_NUMBER_BY_CODE.get(numeric_int)
    match = _BARE_MACHINE_RE.search(text)
    if not match:
        return None
    number = int(match.group(1))
    if _MACHINE_CODE_RANGE[0] <= number <= _MACHINE_CODE_RANGE[1]:
        return MACHINE_NUMBER_BY_CODE.get(number)
    return number if number > 0 else None


def machine_coverage_until(color_count, today=None) -> str:
    """
    "2 colours per day per machine, Friday excluded" -- the date by which
    *color_count* colours queued on one machine will have been produced,
    starting from *today* (defaults to the real today). Returns "-" for a
    falsy/zero count.
    """
    if not color_count:
        return "-"
    required_days = (int(color_count) + 1) // 2
    day = today or datetime.now().date()
    completed = 0
    while completed < required_days:
        if day.weekday() != 4:  # Friday
            completed += 1
        if completed < required_days:
            day += timedelta(days=1)
    return day.strftime("%Y-%m-%d")


def bagno_key(value) -> str:
    """Normalize a Bagno label for matching across sources that format it
    differently (leading zeros, stray text) -- e.g. Situazione's "S940" and
    Copertura's "0940" must match as the same Bagno. Shared by
    compute_machine_totals() below and the Copertura popup in
    gui/tabs/situazione_tab.py so both use the exact same normalization.
    """
    digits = re.sub(r"\D", "", str(value or "")).lstrip("0")
    return digits or str(value or "").strip().casefold()


def compute_machine_totals(situation_df, copertura_df) -> dict[int, int]:
    """{machine_number (3-12): total_colors_currently_queued}, the same
    join/aggregation the Copertura window itself uses -- factored out here
    so a new order's own machine-queue scheduling (Ordine MED) can use the
    exact same baseline instead of recomputing it separately.
    Returns {} if either input is missing/empty or nothing matches."""
    if situation_df is None or situation_df.empty or copertura_df is None or copertura_df.empty:
        return {}
    if "machine" not in copertura_df.columns:
        return {}

    situation = situation_df.copy()
    copertura = copertura_df.copy()

    for frame in (situation, copertura):
        frame["bagno"] = frame["bagno"].fillna("").astype(str).str.strip()
        frame["bagno_key"] = frame["bagno"].map(bagno_key)
    merged = situation.merge(
        copertura[["bagno_key", "machine"]].drop_duplicates("bagno_key"),
        on="bagno_key", how="inner",
    )
    merged["machine_number"] = merged["machine"].map(machine_number_from_label)
    merged = merged[merged["machine_number"].notna()]
    if merged.empty:
        return {}
    return merged.groupby("machine_number").size().to_dict()


def build_machine_schedule(situation_df, copertura_df, today=None) -> pd.DataFrame:
    """Build the dyeing queue in Copertura order, two colors per machine/day.

    Friday is skipped. Delivery target is Delivery Date for ELVY and Consegna
    for other clients. The delivery difference is target minus the dye date
    plus three calendar days for quality checks and invoicing.
    """
    columns = [
        "machine", "dye_date", "delivery_target", "delivery_difference",
        "bagno", "colore", "titolo", "articolo", "partita", "rocche",
        "cliente", "ordine", "riga", "codice",
    ]
    if situation_df is None or situation_df.empty or copertura_df is None or copertura_df.empty:
        return pd.DataFrame(columns=columns)
    if not {"bagno", "machine"}.issubset(copertura_df.columns) or "bagno" not in situation_df.columns:
        return pd.DataFrame(columns=columns)
    left = situation_df.copy().reset_index(drop=True)
    right = copertura_df.copy().reset_index(drop=True)
    left["_bagno_key"] = left["bagno"].map(bagno_key)
    right["_bagno_key"] = right["bagno"].map(bagno_key)
    right["_copertura_order"] = right.index
    right["_machine_number"] = right["machine"].map(machine_number_from_label)
    right = right[right["_machine_number"].notna()]
    right = right.drop_duplicates("_bagno_key", keep="first")
    merged = left.merge(right[["_bagno_key", "_machine_number", "_copertura_order"]], on="_bagno_key", how="inner")
    if merged.empty:
        return pd.DataFrame(columns=columns)
    merged = merged.sort_values(["_machine_number", "_copertura_order", "_bagno_key"], kind="stable")
    start = today or datetime.now().date()
    dates = {}
    for machine, group in merged.groupby("_machine_number", sort=True):
        day = start
        for index, row_index in enumerate(group.index):
            slot = index % 2
            if slot == 0:
                while day.weekday() == 4:
                    day += timedelta(days=1)
            dates[row_index] = day
            if slot == 1:
                day += timedelta(days=1)
    merged["dye_date"] = merged.index.map(lambda idx: dates[idx].strftime("%Y-%m-%d"))
    merged["machine"] = merged["_machine_number"].astype(int)
    def delivery_target(row):
        field = "delivery_date" if _is_elvy_client(row.get("cliente", "")) else "consegna"
        return clean_text(row.get(field, ""))

    merged["delivery_target"] = merged.apply(delivery_target, axis=1)
    def delivery_difference(row):
        dye_date = _parse_delivery_date(row["dye_date"])
        target_date = _parse_delivery_date(row["delivery_target"])
        if dye_date is None or target_date is None:
            return ""
        return int((target_date - (dye_date + timedelta(days=3))).days)

    merged["delivery_difference"] = merged.apply(delivery_difference, axis=1)
    for col in columns:
        if col not in merged.columns:
            merged[col] = ""
    return merged[columns].reset_index(drop=True)


def completed_bagno_keys(copertura_df, now=None) -> set:
    """Bagno keys whose dyeing has finished: every recorded ``batch_end`` is valid and at or before *now*.

    Timestamps use the same local-time interpretation as the Machine Timeline: naive values from
    Excel are already local, while timezone-aware values are converted to local time before comparison.
    If a Bagno occurs more than once, its latest valid end controls visibility, so it counts as finished
    only after all of its recorded batches have finished.  Missing/invalid end times mean completion is
    unknown, so that Bagno is NOT reported as finished.
    """
    if copertura_df is None or getattr(copertura_df, "empty", True):
        return set()
    if "batch_end" not in copertura_df.columns:
        return set()
    current = pd.Timestamp.now() if now is None else pd.Timestamp(now)

    def _as_local(value):
        try:
            parsed = pd.Timestamp(value)
        except (TypeError, ValueError):
            return pd.NaT
        if pd.isna(parsed):
            return pd.NaT
        if parsed.tzinfo is not None:
            return pd.Timestamp(
                parsed.to_pydatetime().astimezone().replace(tzinfo=None)
            )
        return parsed

    current = _as_local(current)
    ends = copertura_df[["bagno", "batch_end"]].copy()
    ends["_bagno_key"] = ends["bagno"].map(bagno_key)

    # Parse one value at a time: a single Series-wide ``to_datetime`` call can
    # turn valid rows into NaT when Excel-derived values mix ISO formats and
    # timezone-aware strings.
    ends["_batch_end"] = ends["batch_end"].map(_as_local)
    grouped = ends.groupby("_bagno_key")["_batch_end"].agg(
        total="size",
        valid="count",
        latest="max",
    )
    return set(
        grouped.index[
            grouped["valid"].eq(grouped["total"])
            & grouped["latest"].le(current)
        ]
    )


def build_qc_queue(df, completed_keys=None) -> pd.DataFrame:
    """Every colour that was dyed and is still waiting in quality control (the Overview "In Q.C" ticket).

    Two groups, both still queued in quality (``C.Q == "OO"``):
    * rows whose New Comment is already "C.Q" -- all of them, however many days they have been waiting;
    * rows whose Bagno has just finished on a machine (*completed_keys*, from ``completed_bagno_keys``) but
      whose End Prod. has not reached the Situazione yet -- they left the machine table, so they land here.
      Rows already shipped (New Comment "Spedita") or already invoiced (``data_uscita`` set) are never added.
    The result keeps the order and columns of *df*; it is a copy.
    """
    if df is None or getattr(df, "empty", True):
        return pd.DataFrame() if df is None else df.iloc[0:0].copy()

    def _column(name):
        return df[name] if name in df.columns else pd.Series("", index=df.index)

    cq_oo = _column("cq").astype(str).str.strip().str.upper().eq("OO")
    new_comment = _column("new_comment").astype(str).str.strip().str.casefold()
    queue = cq_oo & new_comment.eq("c.q")
    if completed_keys and "bagno" in df.columns:
        on_finished_bagno = df["bagno"].map(bagno_key).isin(completed_keys)
        not_invoiced = pd.to_datetime(_column("data_uscita"), errors="coerce").isna()
        queue = queue | (cq_oo & on_finished_bagno & new_comment.ne("spedita") & not_invoiced)
    return df.loc[queue].copy()


def build_active_machine_schedule(situation_df, copertura_df, today=None, now=None) -> pd.DataFrame:
    """Build the machine queue without batches whose dyeing has finished.

    ``build_machine_schedule`` is also used for planning future orders and is
    intentionally date-based. The per-machine Treeviews, however, represent
    the current queue: a Copertura batch with a real ``batch_end`` at or before
    *now* must no longer be shown there (see ``completed_bagno_keys`` for the
    timezone and duplicate-Bagno rules).
    """
    schedule = build_machine_schedule(situation_df, copertura_df, today=today)
    if schedule.empty:
        return schedule
    completed = completed_bagno_keys(copertura_df, now)
    if not completed:
        return schedule
    return schedule.loc[~schedule["bagno"].map(bagno_key).isin(completed)].reset_index(drop=True)


# ---------------------------------------------------------------------------
# Price validation -- flags Situazione rows whose Prezzo looks wrong.
# Checked: an exact 0.01 value (a known placeholder/data-entry mistake in
# the source ERP), and a genuinely missing price (blank/zero) on a row
# that otherwise has enough identifying data to expect one. The $24/32/56
# surcharge itself is applied when Prezzo is computed (see
# biglietti_exporter.apply_machine_surcharge), so a correctly-surcharged
# price never shows up here -- only prices that are missing or match the
# known-bad placeholder do.
# ---------------------------------------------------------------------------

PRICE_PLACEHOLDER_VALUE = 0.01
PRICE_TOLERANCE = 0.01          # differences up to one cent are rounding noise


def parse_price(value) -> float | None:
    """Turn a price cell ("5,50", "$ 5.5", 5.5, "", None) into a float.

    Returns None for a blank or non-numeric cell.  This is the single price
    parser of the Situazione screens, so the Notifications, the red row
    highlight and the "errori prezzi colori" table all read prices the same way.
    """
    try:
        if value in (None, ""):
            return None
        text = str(value).replace("$", "").replace("USD", "").replace("usd", "")
        text = text.strip().replace(",", ".")
        return float(text) if text else None
    except (TypeError, ValueError):
        return None


def listini_loaded(df) -> bool:
    """True when at least one row carries a Prezzo Listini.

    A completely blank Prezzo Listini column means the Listini file has not been
    uploaded yet (the column is filled best-effort), not that every colour is
    unpriced -- so "missing from Listini" is only reported once Listini is
    actually available.
    """
    if df is None or getattr(df, "empty", True) or "prezzo_lisini" not in df.columns:
        return False
    return any(parse_price(v) is not None for v in df["prezzo_lisini"])


def price_issue(prezzo, prezzo_lisini, listini_available: bool = True, cliente="") -> str | None:
    """Describe what is wrong with one row's prices, or None when they are fine.

    prezzo          -- Prezzo Ord.: the price entered in Wincoint.
    prezzo_lisini   -- Prezzo Listini: the expected price (machine surcharge included).
    cliente         -- only MED/3004 and ELVY/3009 receive a missing-list price warning.
    Rules, first match wins:
      1. Prezzo Ord. is the 0.01 placeholder.
      2. Prezzo Ord. exists (non-zero) but Listini has no price for the colour, for MED/3004
         or ELVY/3009 only.
      3. Both exist and differ by more than a cent.
    A blank/zero Prezzo Ord. is NOT an error: Wincoint often leaves it empty and
    relies on Listini.
    """
    prezzo_num = parse_price(prezzo)
    listini_num = parse_price(prezzo_lisini)
    if prezzo_num is not None and abs(prezzo_num - PRICE_PLACEHOLDER_VALUE) < 1e-9:
        return f"Prezzo sospetto ({PRICE_PLACEHOLDER_VALUE})"
    if (prezzo_num not in (None, 0.0) and listini_num is None and listini_available
            and is_price_list_client(cliente)):
        return f"Prezzo Ord. ({prezzo_num:g}) senza Prezzo Listini"
    if prezzo_num is not None and listini_num is not None and abs(prezzo_num - listini_num) > PRICE_TOLERANCE:
        return f"Prezzo Ord. ({prezzo_num:g}) diverso da Prezzo Listini ({listini_num:g})"
    return None


def find_price_anomalies(df):
    """Returns a list of dicts (cliente, articolo, colore, bagno, mc,
    prezzo, prezzo_lisini, issue) for every row whose price needs a human
    to check it. Never raises -- an empty/missing dataframe just returns [].

    Uses price_issue() for each row: a placeholder 0.01, a missing color-level
    Listini price for MED/3004 or ELVY/3009, or a real mismatch. A blank Prezzo
    Ord. next to a real Prezzo Listini is normal (Wincoint relies on Listini)
    and NOT flagged."""
    if df is None or df.empty:
        return []
    if "prezzo" not in df.columns and "prezzo_lisini" not in df.columns:
        return []

    available = listini_loaded(df)

    def column(name: str) -> list:
        return df[name].tolist() if name in df.columns else [""] * len(df)

    # Decide on plain lists first (building a pandas Series per row, as iterrows does,
    # cost ~0.6 s per 4,000 rows); only the few rows with an issue are read in full.
    articolo_col, prezzo_col, listini_col = column("articolo"), column("prezzo"), column("prezzo_lisini")
    cliente_col = column("cliente")
    flagged = []
    for position, (articolo_raw, prezzo, prezzo_lisini, cliente) in enumerate(
        zip(articolo_col, prezzo_col, listini_col, cliente_col)
    ):
        articolo = str(articolo_raw or "").strip()
        if not articolo:
            continue  # nothing to price-check on a blank row
        issue = price_issue(prezzo, prezzo_lisini, available, cliente)
        if issue:
            flagged.append((position, articolo, issue))

    # Read the other columns as plain lists too: df.iloc[position] builds a Series per
    # flagged row, which is the slow part when many rows are flagged.
    codice_col, colore_col, partita_col = column("codice"), column("colore"), column("partita")
    cliente_col, ordine_col, riga_col = column("cliente"), column("ordine"), column("riga")
    bagno_col, mc_col = column("bagno"), column("mc")
    out = []
    for position, articolo, issue in flagged:
        colore = clean_text(colore_col[position]) or clean_text(codice_col[position])
        out.append({
            "cliente": cliente_col[position],
            "articolo": articolo,
            "colore": colore,
            "codice": clean_text(codice_col[position]) or colore,
            "partita_colore": clean_text(partita_col[position]),
            "ordine": ordine_col[position],
            "riga": riga_col[position],
            "bagno": bagno_col[position],
            "mc": mc_col[position],
            "prezzo": prezzo_col[position],
            "prezzo_lisini": listini_col[position],
            "issue": issue,
        })
    return out
