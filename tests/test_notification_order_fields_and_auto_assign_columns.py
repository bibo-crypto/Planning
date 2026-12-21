"""Notifications carry Ordine/Riga; Smart Auto-Assign shows Codice/Colore in Situazione's order."""
from types import SimpleNamespace

import pandas as pd
import pytest


@pytest.fixture
def store(tmp_path, monkeypatch):
    from utility import notifications
    monkeypatch.setattr(notifications, "_PATH", tmp_path / "notifications.json")
    return notifications


def test_notification_keeps_ordine_and_riga_as_readable_text(store):
    store.add("k1", "Title", "Message", "Situazione Generale", ordine="O-1234", riga=7.0)
    store.add("k2", "Title", "Message", "Situazione Generale", ordine=float("nan"), riga=None)
    store.add("k3", "Title", "Message", "Prezzi")            # producers without an order row
    by_key = {n["key"]: n for n in store.list_open()}
    assert (by_key["k1"]["ordine"], by_key["k1"]["riga"]) == ("O-1234", "7")     # 7.0 -> "7"
    assert (by_key["k2"]["ordine"], by_key["k2"]["riga"]) == ("", "")            # nan/None -> blank
    assert (by_key["k3"]["ordine"], by_key["k3"]["riga"]) == ("", "")


def test_notifications_saved_before_the_new_fields_still_load(store):
    store._write([{"key": "old", "title": "t", "message": "m", "page": "p", "created_at": "2026-01-01T00:00:00"}])
    item = store.list_all()[0]
    assert item["ordine"] == "" and item["riga"] == ""


def test_notification_table_and_export_have_ordine_and_riga_after_partita_colore():
    from gui.gui import NOTIFICATION_COLUMNS
    fields = [column[0] for column in NOTIFICATION_COLUMNS]
    assert fields.index("partita_colore") + 1 == fields.index("ordine") and fields.index("ordine") + 1 == fields.index("riga")


def test_situazione_price_notifications_carry_ordine_and_riga(monkeypatch):
    import exporters.biglietti_exporter as biglietti_exporter
    from gui.tabs.situazione_refresh import SituationRefreshMixin

    monkeypatch.setattr(biglietti_exporter, "load_prezzo_lookup", lambda: ({}, None))
    frame = pd.DataFrame([{"cliente": "MED", "articolo": "C130027S", "codice": "440", "colore": "Blue", "partita": "9001",
                           "prezzo": "3.5", "mc": "", "comment": "", "ordine": "O-1234", "riga": 7.0}])
    _result, pending = SituationRefreshMixin._recompute_prezzo_densita_for_frame(SimpleNamespace(), frame)
    added = [entry for entry in pending if entry[0] == "add"]
    assert added and all(entry[-2:] == ("O-1234", 7.0) for entry in added)


def test_missing_listini_price_notifications_are_limited_to_med_and_elvy():
    from gui.tabs.situazione_refresh import SituationRefreshMixin

    frame = pd.DataFrame([
        {"cliente": "OTHER", "articolo": "A1", "codice": "1", "colore": "Red", "partita": "P1", "prezzo": "5"},
        {"cliente": "3004", "articolo": "A2", "codice": "2", "colore": "Blue", "partita": "P2", "prezzo": "5"},
        {"cliente": "ELVY", "articolo": "A3", "codice": "3", "colore": "Green", "partita": "P3", "prezzo": "5"},
    ])
    _, pending = SituationRefreshMixin._recompute_prezzo_densita_for_frame(SimpleNamespace(), frame, price_lookup={})

    missing = [entry for entry in pending if entry[0] == "add" and entry[2] == "Prezzo Listini mancante"]
    assert [entry[6] for entry in missing] == ["P2 (Blue)", "P3 (Green)"]


def test_non_price_list_customers_do_not_compare_order_prices_to_category_fallback(monkeypatch):
    import exporters.biglietti_exporter as biglietti_exporter
    from gui.tabs.situazione_refresh import SituationRefreshMixin

    monkeypatch.setattr(
        biglietti_exporter, "prezzo_match_for",
        lambda *_args: (5.0, True, "MED-Cottone", 66),
    )
    frame = pd.DataFrame([
        {"cliente": "OTHER", "articolo": "A1", "codice": "1", "partita": "P1", "prezzo": "8"},
        {"cliente": "MED", "articolo": "A2", "codice": "2", "partita": "P2", "prezzo": "8"},
    ])
    result, pending = SituationRefreshMixin._recompute_prezzo_densita_for_frame(
        SimpleNamespace(), frame, price_lookup={}
    )

    additions = [entry for entry in pending if entry[0] == "add"]
    assert result["prezzo_lisini"].tolist() == ["", 5.0]
    assert all(entry[6] != "P1" for entry in additions)
    assert any(entry[2] == "Color price differs from Prezzi" and entry[6] == "P2" for entry in additions)


def test_the_001_placeholder_is_notified_for_every_customer_but_a_missing_listini_price_only_for_med_and_elvy(monkeypatch):
    import exporters.biglietti_exporter as biglietti_exporter
    from gui.tabs.situazione_refresh import SituationRefreshMixin

    monkeypatch.setattr(biglietti_exporter, "prezzo_match_for", lambda *_args: (5.0, True, "MED-Cottone", 66))   # category fallback
    frame = pd.DataFrame([
        {"cliente": "OTHER", "articolo": "A1", "codice": "1", "partita": "P1", "prezzo": "0.01"},
        {"cliente": "MED", "articolo": "A2", "codice": "2", "partita": "P2", "prezzo": "0.01"},
    ])
    _, pending = SituationRefreshMixin._recompute_prezzo_densita_for_frame(SimpleNamespace(), frame, price_lookup={})
    suspicious = {entry[6] for entry in pending if entry[0] == "add" and entry[2] == "Prezzo Ord. sospetto (0.01)"}
    assert suspicious == {"P1", "P2"}
    assert not any(entry[0] == "add" and entry[2] == "Prezzo Listini mancante" for entry in pending)


def test_price_refresh_resolves_old_missing_listini_alerts_for_other_customers(store):
    from gui.tabs.situazione_refresh import SituationRefreshMixin

    store.add("situazione-price-missing:A1:1:P1", "Prezzo Listini mancante", "old", "Situazione Generale")
    frame = pd.DataFrame([
        {"cliente": "OTHER", "articolo": "A1", "codice": "1", "partita": "P1", "prezzo": "5"},
    ])
    _, pending = SituationRefreshMixin._recompute_prezzo_densita_for_frame(
        SimpleNamespace(), frame, price_lookup={}
    )
    SituationRefreshMixin._sync_price_notifications(pending, persist_additions=True)

    assert store.list_open() == []
    assert store.list_all()[0]["resolved"] is True


def test_auto_assign_preview_columns_follow_situazione_generale_order():
    from gui.tabs.shared_order_actions import AUTO_ASSIGN_COLUMNS, AUTO_ASSIGN_HEADINGS, AUTO_ASSIGN_WIDTHS
    from gui.tabs.situazione_tab import COLUMN_SPEC

    assert {"codice", "colore"} <= set(AUTO_ASSIGN_COLUMNS)
    assert set(AUTO_ASSIGN_COLUMNS) == set(AUTO_ASSIGN_HEADINGS) == set(AUTO_ASSIGN_WIDTHS)
    situazione_order = [key for key, _header, _type in COLUMN_SPEC]
    shared = [c for c in AUTO_ASSIGN_COLUMNS if c in situazione_order]
    assert shared == sorted(shared, key=situazione_order.index)                  # cliente, articolo, codice, colore, rocche
    assert AUTO_ASSIGN_COLUMNS.index("colore") < AUTO_ASSIGN_COLUMNS.index("partita_col") < AUTO_ASSIGN_COLUMNS.index("rocche")


def test_open_notification_without_ordine_riga_is_filled_in_by_the_next_report(store):
    store._write([{"key": "situazione-price:A:440:9001", "title": "t", "message": "m", "page": "p",
                   "partita_colore": "9001", "category": "Prices", "severity": "medium", "status": "open",
                   "created_at": "2026-10-01T00:00:00", "resolved": False, "snoozed_until": ""}])
    assert store.add("situazione-price:A:440:9001", "t", "m", "p", ordine="O-77", riga=3.0) is False   # not a new one
    items = store.list_open()
    assert len(items) == 1 and (items[0]["ordine"], items[0]["riga"]) == ("O-77", "3")
    store.add("situazione-price:A:440:9001", "t", "m", "p", ordine="O-99", riga=9)                      # never overwritten
    assert store.list_open()[0]["ordine"] == "O-77"


def test_price_notification_sync_resolves_old_issues_and_keeps_current_and_other_alerts(store):
    from gui.tabs.situazione_refresh import SituationRefreshMixin

    store.add("situazione-price-mismatch:old", "Old price", "stale", "Situazione Generale", "high")
    store.add("situazione-price-mismatch:current", "Current price", "current", "Situazione Generale", "high")
    store.add("situazione-raw-yarn-available:batch", "Yarn", "unrelated", "Situazione Generale")

    SituationRefreshMixin._sync_price_notifications([
        ("add", "situazione-price-mismatch:current", "Current price", "current",
         "Situazione Generale", "high", "batch", "O-1", 1),
    ], persist_additions=True)

    open_keys = {item["key"] for item in store.list_open()}
    assert open_keys == {"situazione-price-mismatch:current"}


def test_refresh_price_notifications_rebuilds_from_sqlite_sources(store, monkeypatch):
    import threading
    import exporters.biglietti_exporter as biglietti_exporter
    import utility.source_manager as source_manager
    import gui.tabs.situazione_refresh as refresh_module
    from gui.tabs.situazione_refresh import SituationRefreshMixin

    sources = {
        "wincoint": pd.DataFrame([{"partita": "new"}]),
        "dfm": pd.DataFrame([{"partita": "new", "mc": 24}]),
        "listini": pd.DataFrame([{"CLARTICOLO": "A", "PREZZOLPZ": 5.0}]),
    }
    loaded = []
    monkeypatch.setattr(source_manager, "load", lambda name: loaded.append(name) or sources[name])
    monkeypatch.setattr(biglietti_exporter, "load_prezzo_lookup", lambda: ({("A", "1"): (1, 5.0)}, "SQLite"))
    monkeypatch.setattr(
        refresh_module.business_logic,
        "compute_situation",
        lambda orders_df, dfm_df: pd.DataFrame([{"partita": "new"}]),
    )
    pending = [
        ("add", "situazione-price-mismatch:new", "Current price", "current",
         "Situazione Generale", "high", "new", "O-1", 1),
    ]
    received_lookups = []

    def recompute(self, frame, price_lookup=None):
        received_lookups.append(price_lookup)
        return frame, pending

    monkeypatch.setattr(SituationRefreshMixin, "_recompute_prezzo_densita_for_frame", recompute)
    monkeypatch.setattr(refresh_module, "post_to_ui", lambda widget, callback, *args: callback(*args))

    store.add("situazione-price-mismatch:old", "Old price", "stale", "Situazione Generale", "high")
    store.add("situazione-raw-yarn-available:batch", "Yarn", "unrelated", "Situazione Generale")
    done = threading.Event()
    errors = []
    widget = type("Widget", (SituationRefreshMixin,), {})()

    SituationRefreshMixin.refresh_price_notifications_from_db(
        widget,
        lambda error: (errors.append(error), done.set()),
    )

    assert done.wait(5)
    assert errors == [None]
    assert set(loaded) == {"wincoint", "dfm", "listini"}
    assert received_lookups == [{("A", "1"): (1, 5.0)}]       # the lookup that was checked is the one used
    assert {item["key"] for item in store.list_open()} == {"situazione-price-mismatch:new"}
