"""Checks across the program's pages: Situazione vs a fresh calculation, open orders vs Uscita / Wincoint, alerts that share a cause."""
from datetime import datetime, timedelta

import pandas as pd
import pytest

from calculate import situazione as situazione_logic
from calculate.analysis import checks_program as cp
from calculate.analysis.findings import Severity
from calculate.analysis.inputs import ProgramState
from calculate.analysis.settings import make

NOW = datetime(2026, 12, 10, 21, 0)
SETTINGS = make(now=NOW)


def frames(partite=("100", "101", "102")):
    wincoint = pd.DataFrame({
        "cliente": ["3200"] * len(partite), "articolo": ["C010034S"] * len(partite), "codice": ["780002"] * len(partite),
        "colore": ["BEIGE"] * len(partite), "ordine": ["0/001"] * len(partite), "riga": ["1"] * len(partite),
        "data": [pd.Timestamp("2026-11-01")] * len(partite), "consegna": [pd.Timestamp("2026-12-20")] * len(partite), "partita": list(partite),
        "rocche": ["100,00"] * len(partite), "comment": [""] * len(partite), "cq": ["OO"] * len(partite),
        "prezzo": ["USD 5,00"] * len(partite)})
    return {
        "wincoint": wincoint,
        "dfm": pd.DataFrame({"partita": list(partite), "mc": [8.0] * len(partite), "bagno": ["T1"] * len(partite), "articolo": ["C010034S"] * len(partite)}),
        "data_prod": pd.DataFrame({"partita": ["100"], "end_prod": ["05/12/26"]}),
        "copertura": pd.DataFrame({"bagno": ["T9"], "planedate": ["IN MACC."], "machine": ["3303"],
                                   "batch_start": [pd.Timestamp("2026-12-08 03:00")], "batch_end": [pd.Timestamp("2026-12-08 10:00")]}),
        "uscita": pd.DataFrame({"partita": ["999"], "data_uscita": [pd.Timestamp("2026-12-09")]}),
        "qualita": pd.DataFrame({"partita": ["999"], "data_qualita": [pd.Timestamp("2026-12-08")]}),
    }


def state(**kw) -> ProgramState:
    return ProgramState(**{"ready": {}, **kw})


def stored_from(fresh_frames, **changes) -> pd.DataFrame:
    fresh = situazione_logic.compute_situation(
        orders_df=fresh_frames["wincoint"], dfm_df=fresh_frames["dfm"], data_prod_df=fresh_frames["data_prod"],
        copertura_df=fresh_frames["copertura"], uscita_df=fresh_frames["uscita"], qualita_df=fresh_frames["qualita"], codes_map={})
    rows = fresh.astype(object).where(fresh.notna(), "").astype(str)
    for partita, columns in changes.items():
        for column, value in columns.items():
            rows.loc[rows["partita"] == partita, column] = value
    return rows


# ----------------------------------------------------------------------------- Situazione vs a fresh calculation
def test_a_situazione_that_matches_the_sources_raises_nothing():
    f = frames()
    assert cp.check_situazione_stale(state(frames=f, states=stored_from(f), codes_map={}), SETTINGS) == []


def test_a_stale_row_is_listed_with_the_old_and_the_new_value():
    f = frames()
    f["uscita"] = pd.DataFrame({"partita": ["101"], "data_uscita": [pd.Timestamp("2026-12-10")]})                     # shipped after Situazione was built
    stale = stored_from(frames(), **{"101": {}})
    found = cp.check_situazione_stale(state(frames=f, states=stale, codes_map={}), SETTINGS)
    assert len(found) == 1 and found[0].severity is Severity.MEDIUM and found[0].page == "Situazione"
    assert any(line.startswith("data_uscita: 1 Partite (e.g. 101:") for line in found[0].examples)


def test_it_says_when_situazione_is_older_than_the_newest_upload():
    f = frames()
    f["uscita"] = pd.DataFrame({"partita": ["101"], "data_uscita": [pd.Timestamp("2026-12-10")]})
    stale = stored_from(frames())
    stale["last_seen_at"] = "2026-12-09T21:47:30"
    uploads = {"uscita": {"uploaded_at": "2026-12-10T17:57:57"}}
    found = cp.check_situazione_stale(state(frames=f, states=stale, codes_map={}, uploads=uploads), SETTINGS)
    assert "last built on 09/12 21:47" in found[0].detail and "uploaded on 10/12 17:57" in found[0].detail


def test_a_calendar_only_change_is_not_a_business_change_and_a_flag_alone_is_low():
    f = frames()
    only_days = stored_from(f, **{"100": {"days_in_qc": "99"}})
    assert cp.check_situazione_stale(state(frames=f, states=only_days, codes_map={}), SETTINGS) == []
    flag = stored_from(f, **{"100": {"custom": "Check"}})
    found = cp.check_situazione_stale(state(frames=f, states=flag, codes_map={}), SETTINGS)
    assert found[0].severity is Severity.LOW and found[0].count == 1


def test_partite_that_appeared_or_disappeared_are_counted():
    f = frames(("100", "101", "102"))
    stored = stored_from(frames(("100", "101", "777")))
    found = cp.check_situazione_stale(state(frames=f, states=stored, codes_map={}), SETTINGS)
    lines = " | ".join(found[0].examples)
    assert "1 Partite in the sources are not in Situazione yet (e.g. 102)" in lines
    assert "1 Partite in Situazione are no longer in Wincoint (e.g. 777)" in lines


def test_without_wincoint_or_stored_rows_nothing_is_compared():
    f = frames()
    assert cp.check_situazione_stale(state(frames={}, states=stored_from(f)), SETTINGS) == []
    assert cp.check_situazione_stale(state(frames=f, states=None), SETTINGS) == []


# ----------------------------------------------------------------------------- open orders
def orders(*rows):
    return pd.DataFrame([{"Partita Col": p, "Cliente": "MED", "Articolo": "C1", "Consegna": c} for p, c in rows])


def order_state(order_rows, shipped, in_wincoint):
    return state(orders=orders(*order_rows),
                 frames={"uscita": pd.DataFrame({"partita": shipped}), "wincoint": pd.DataFrame({"partita": in_wincoint})})


def by_check(found):
    return {f.check: f for f in found}


def test_shipped_orders_are_found_even_when_the_partita_is_written_differently():
    st = order_state([("155995.0", "2026-03-19"), (" 156028 ", "2026-03-24"), ("160040", "2026-12-20")],
                     shipped=["155995", "156028"], in_wincoint=["160040"])
    found = by_check(cp.check_open_orders(st, SETTINGS))
    shipped = found["program.orders_shipped_still_open"]
    assert shipped.count == 2 and shipped.severity is Severity.MEDIUM and "2 of 3 open orders already shipped (67%)" in shipped.title
    assert "days past delivery" not in " ".join(shipped.examples)          # a shipped order is not "late"
    assert "program.orders_late" not in found and "program.orders_vanished" not in found


def test_a_few_shipped_orders_are_only_a_low_finding():
    rows = [(str(i), "2026-12-20") for i in range(10)]
    st = order_state(rows, shipped=["0"], in_wincoint=[str(i) for i in range(1, 10)])
    assert by_check(cp.check_open_orders(st, SETTINGS))["program.orders_shipped_still_open"].severity is Severity.LOW


def test_an_order_that_is_neither_shipped_nor_in_wincoint_is_flagged():
    st = order_state([("159160", "2026-10-09"), ("160040", "2026-12-20")], shipped=[], in_wincoint=["160040"])
    found = by_check(cp.check_open_orders(st, SETTINGS))
    vanished = found["program.orders_vanished"]
    assert vanished.count == 1 and "1 open order not shipped but no longer in Wincoint" == vanished.title
    assert "62 days past delivery" in vanished.examples[0]


def test_only_orders_still_to_ship_count_as_late_and_the_oldest_comes_first():
    st = order_state([("1", "2026-10-09"), ("2", "2026-12-05"), ("3", "2026-12-20"), ("4", "2026-03-19")],
                     shipped=["4"], in_wincoint=["1", "2", "3"])
    late = by_check(cp.check_open_orders(st, SETTINGS))["program.orders_late"]
    assert late.count == 2 and late.title == "2 of 3 orders still to ship are past the delivery date"
    assert late.examples[0].startswith("Partita 1,") and "62 days late" in late.detail


def test_no_open_orders_or_no_partita_column_means_no_finding():
    assert cp.check_open_orders(state(orders=None, frames={}), SETTINGS) == []
    assert cp.check_open_orders(state(orders=pd.DataFrame({"x": [1]}), frames={}), SETTINGS) == []


def test_without_uscita_nothing_is_called_shipped():
    st = state(orders=orders(("1", "2026-12-20")), frames={"wincoint": pd.DataFrame({"partita": ["1"]})})
    assert cp.check_open_orders(st, SETTINGS) == []


# ----------------------------------------------------------------------------- alerts
def alert(message, title="Prezzo Listini mancante", **kw):
    return {"key": message, "title": title, "message": message, "page": "Prezzi", "category": "Prices", "status": "open", **kw}


def test_three_open_alerts_about_one_article_are_reported_as_one_cause():
    items = [alert(f"Articolo C700003S, color code {code}: Prezzo Ord. 9.60 exists but Listini has no matching price.") for code in ("780002", "780003", "780002")]
    items += [alert("Articolo C700004S, color code 780002: Prezzo Ord. 9.60 exists but Listini has no matching price."),
              alert("Articolo C700003S, color code 780009: x", status="resolved")]
    found = cp.check_alerts_sharing_a_cause(state(notifications=items), SETTINGS)
    assert [f.check for f in found] == ["program.alerts_one_article.C700003S"]
    assert found[0].count == 3 and "Colour codes: 780002, 780003." in found[0].detail and found[0].page == "Prezzi"


def test_two_alerts_about_an_article_are_not_a_pattern():
    items = [alert("Articolo C700003S, color code 1: x"), alert("Articolo C700003S, color code 2: y")]
    assert cp.check_alerts_sharing_a_cause(state(notifications=items), SETTINGS) == []


# ----------------------------------------------------------------------------- orders waiting for yarn
def waiting_states(rows):
    return pd.DataFrame([{"partita": str(i), "cliente": c, "articolo": a, "titolo": t, "data": d, "consegna": due, "rocche": r,
                          "new_comment": status} for i, (c, a, t, d, due, r, status) in enumerate(rows, start=1)])


def test_orders_waiting_for_yarn_are_ranked_by_what_they_hold_up():
    rows = [("3004", "C1", "30/1", "2026-11-01", "2026-12-01", "100,00", "Filato"),     # 9 days past delivery
            ("3004", "C1", "30/1", "2026-12-01", "2026-12-15", "50,00", "Filato"),      # due in 5 days
            ("3004", "C2", "60/1", "2026-12-05", "2026-12-25", "500,00", "Filato"),     # due in 15 days: neither
            ("3004", "C3", "9/1", "2026-12-05", "2027-02-01", "900,00", "Filato"),      # not due for a long time
            ("3004", "C9", "1/1", "2026-12-05", "2026-11-01", "10,00", "pronto da spedire"),   # not waiting for yarn
            ("3009", "C4", "20/1", "2026-10-01", "2026-11-01", "70,00", "Filato")]      # ELVY: Consegna is not judged
    found = cp.check_yarn_waiting(state(states=waiting_states(rows)), SETTINGS)
    assert len(found) == 1
    finding = found[0]
    assert finding.title == "5 orders wait for yarn; 1 are past their delivery date and 1 are due within 14 days"
    assert finding.severity is Severity.MEDIUM and finding.count == 5 and finding.page == "Situazione"
    assert finding.examples[0] == "C1 (30/1): 2 orders, 150 rocche — 1 past delivery, 1 due soon, oldest wait 39 days"
    assert "1 ELVY order is not judged" in finding.detail and "Median wait" in finding.detail
    assert [line.split(" ")[0] for line in finding.examples] == ["C1", "C3", "C2", "C4"]     # late, then soon, then most rocche


def test_nothing_late_is_only_a_low_finding_and_no_waiting_orders_is_no_finding():
    rows = [("3004", "C1", "30/1", "2026-12-01", "2027-02-01", "10,00", "Filato")]
    assert cp.check_yarn_waiting(state(states=waiting_states(rows)), SETTINGS)[0].severity is Severity.LOW
    assert cp.check_yarn_waiting(state(states=waiting_states([("3004", "C1", "30/1", "2026-12-01", "2026-12-20", "1", "C.Q")])), SETTINGS) == []
    assert cp.check_yarn_waiting(state(states=None), SETTINGS) == []
    assert cp.check_yarn_waiting(state(states=pd.DataFrame({"partita": ["1"]})), SETTINGS) == []


def test_an_order_without_a_readable_delivery_date_is_never_called_late():
    rows = [("3004", "C1", "30/1", "2026-11-01", "", "10,00", "Filato")]
    finding = cp.check_yarn_waiting(state(states=waiting_states(rows)), SETTINGS)[0]
    assert "0 past delivery" in finding.examples[0] and finding.severity is Severity.LOW


# ----------------------------------------------------------------------------- every row goes to the Excel extract
def test_all_shipped_orders_are_items_not_only_the_five_shown():
    rows = [(str(i), "2026-12-20") for i in range(1, 9)] + [("100", "2026-12-20")]
    st = order_state(rows, shipped=[str(i) for i in range(1, 9)], in_wincoint=["100"])
    found = by_check(cp.check_open_orders(st, SETTINGS))["program.orders_shipped_still_open"]
    assert found.count == 8 and len(found.examples) == 5 and len(found.items) == 8
    assert found.items[0]["Partita Col"] == "1" and "Delete Shipped Colors" in found.items[0]["Suggested fix"]
    assert found.items[0]["Consegna"] == "2026-12-20"


def test_every_changed_value_in_situazione_is_an_item_with_the_value_before_and_after():
    f = frames()
    stale = stored_from(f, **{"100": {"tinto": "2026-11-01"}, "101": {"data_uscita": "2026-11-02"}})
    found = cp.check_situazione_stale(state(frames=f, states=stale, codes_map={}), SETTINGS)[0]
    columns = {(i["Partita"], i["Column"]) for i in found.items}
    assert {("100", "tinto"), ("101", "data_uscita")} <= columns
    item = next(i for i in found.items if i["Column"] == "tinto")
    assert item["Stored value"] == "2026-11-01" and item["Value after a Refresh"] != "" and item["Suggested fix"] == "Press Refresh in Situazione"


def test_every_waiting_order_is_an_item_with_its_status():
    rows = [("3004", "C1", "30/1", "2026-11-01", "2026-12-01", "100,00", "Filato"),
            ("3004", "C1", "30/1", "2026-12-01", "2026-12-15", "50,00", "Filato"),
            ("3004", "C3", "9/1", "2026-12-05", "2027-02-01", "900,00", "Filato"),
            ("3009", "C4", "20/1", "2026-10-01", "2026-11-01", "70,00", "Filato")]
    finding = cp.check_yarn_waiting(state(states=waiting_states(rows)), SETTINGS)[0]
    assert len(finding.items) == 4 and len(finding.examples) <= 7
    assert [i["Status"] for i in finding.items] == ["Past delivery", "Due within 14 days", "Later", "ELVY: delivery date is calculated"]
    assert {"Articolo", "Partita", "Rocche", "Consegna", "Days waiting"} <= set(finding.items[0])
