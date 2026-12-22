"""Finished colours leave the machine tables live, the Timeline keeps them a week, and "finished" is not a machine state.

Pure logic first (no Tk), then the Tk pages: the Overview machine window/cards and the Timeline's machine table.
"""
import inspect
import time
import tkinter as tk
from datetime import datetime, timedelta
from tkinter import ttk
from types import SimpleNamespace

import pandas as pd
import pytest

from calculate import machine_timeline as mt
from calculate import situazione
from gui.tabs import overview_tab
from gui.tabs.machine_timeline_tab import MachineTimelineTab
from gui.tabs.overview_tab import OverviewTab
from tests import test_startup_pages as startup

start_app = startup.start_app                    # the real-application fixture of the startup tests

NOW = datetime(2026, 11, 20, 12, 0)


def _cop(rows):
    """rows: (bagno, machine, start, end) -> a Copertura frame."""
    return pd.DataFrame({
        "bagno": [r[0] for r in rows], "machine": [r[1] for r in rows],
        "batch_start": pd.to_datetime([r[2] for r in rows]),
        "batch_end": pd.to_datetime([r[3] for r in rows]),
    })


def _sit(bagni):
    return pd.DataFrame({
        "bagno": bagni, "partita": [f"P{b}" for b in bagni], "codice": [f"T{b}" for b in bagni],
        "colore": [f"C{b}" for b in bagni], "cliente": ["X"] * len(bagni),
    })


def _ago(**delta):
    return NOW - timedelta(**delta)


# ------------------------------------------------------------------ one week on the Timeline
def test_a_colour_dyed_yesterday_is_still_drawn_and_leaves_the_machine_list():
    cop = _cop([("100", "3304", _ago(days=2), _ago(days=1)), ("101", "3304", _ago(hours=3), NOW + timedelta(hours=9))])
    sit = _sit(["100", "101"])
    assert situazione.completed_bagno_keys(cop, NOW) == {"100"}
    assert list(situazione.build_active_machine_schedule(sit, cop, today=NOW.date(), now=NOW)["bagno"]) == ["101"]
    assert list(mt.build_blocks(sit, cop, None, NOW)["bagno"]) == ["100", "101"]      # the Timeline still shows it


def test_a_colour_dyed_six_days_ago_is_on_the_timeline_but_not_in_the_machine_list():
    cop = _cop([("100", "3304", _ago(days=6, hours=12), _ago(days=6))])
    assert list(mt.build_blocks(_sit(["100"]), cop, None, NOW)["bagno"]) == ["100"]
    assert situazione.build_active_machine_schedule(_sit(["100"]), cop, today=NOW.date(), now=NOW).empty


def test_a_colour_dyed_eight_days_ago_is_gone_from_the_timeline():
    cop = _cop([("100", "3304", _ago(days=8, hours=12), _ago(days=8))])
    assert mt.build_blocks(_sit(["100"]), cop, None, NOW).empty


def test_the_week_boundary_matches_block_expired():
    just_inside = _cop([("100", "3304", _ago(days=8), _ago(days=7) + timedelta(seconds=1))])
    exactly = _cop([("100", "3304", _ago(days=8), _ago(days=mt.TIMELINE_RETENTION_DAYS))])
    assert len(mt.build_blocks(None, just_inside, None, NOW)) == 1
    assert mt.build_blocks(None, exactly, None, NOW).empty                            # same rule as block_expired


def test_the_retention_is_one_constant():
    assert mt.TIMELINE_RETENTION_DAYS == 7


def test_drop_expired_is_what_the_page_applies_on_every_tick():
    cop = _cop([("100", "3304", _ago(days=9), _ago(days=8)), ("101", "3304", _ago(days=2), _ago(days=1))])
    blocks = mt.build_blocks(None, cop, None, NOW - timedelta(days=8))                 # built a week ago: both still shown
    assert list(blocks["bagno"]) == ["100", "101"]
    kept = mt.drop_expired(blocks, NOW)
    assert list(kept["bagno"]) == ["101"] and list(kept.index) == [0]                 # positions renumbered
    assert mt.drop_expired(blocks, NOW - timedelta(days=8)) is blocks                 # nothing expired: untouched


def test_the_display_rules_never_change_the_source_data():
    cop = _cop([("100", "3304", _ago(days=30), _ago(days=29))])
    sit = _sit(["100"])
    cop_before, sit_before = cop.copy(), sit.copy()
    mt.build_blocks(sit, cop, None, NOW)
    situazione.build_active_machine_schedule(sit, cop, today=NOW.date(), now=NOW)
    pd.testing.assert_frame_equal(cop, cop_before)
    pd.testing.assert_frame_equal(sit, sit_before)


def test_completed_bagno_keys_keeps_the_rules_of_the_active_schedule():
    cop = pd.DataFrame({"bagno": ["100", "100", "200", "300"],
                        "batch_end": ["2026-11-19 10:00:00", None, "2026-11-19 10:00:00", "2026-11-21 10:00:00"]})
    assert situazione.completed_bagno_keys(cop, NOW) == {"200"}      # 100 has an unknown end, 300 ends in the future
    assert situazione.completed_bagno_keys(None, NOW) == set()
    assert situazione.completed_bagno_keys(cop.drop(columns="batch_end"), NOW) == set()


def test_completed_bagno_keys_uses_local_time_like_the_machine_timeline():
    offset = datetime.now().astimezone().utcoffset() or timedelta(0)
    if offset == timedelta(0):
        pytest.skip("UTC has no local/UTC offset to distinguish naive Excel timestamps")
    local_now = datetime.now().replace(microsecond=0)
    offset_delta = abs(offset) / 2
    batch_end = local_now - offset_delta if offset > timedelta(0) else local_now + offset_delta
    cop = pd.DataFrame({"bagno": ["100"], "batch_end": [batch_end]})

    assert ("100" in situazione.completed_bagno_keys(cop)) is (offset > timedelta(0))


# ------------------------------------------------------------------ machine state: no "finished"
def _state(blocks, machines):
    page = SimpleNamespace(_blocks=blocks, _machines=machines)
    MachineTimelineTab._index_blocks(page)
    return MachineTimelineTab._compute_machine_state(page, NOW)


def test_a_machine_whose_work_is_all_dyed_is_empty_and_there_is_no_finished_state():
    cop = _cop([("100", "3304", _ago(days=2), _ago(days=1)),                                  # machine 6: all dyed
                ("200", "3307", _ago(hours=3), NOW + timedelta(hours=9)),                     # machine 7: running
                ("300", "3303", NOW + timedelta(hours=4), NOW + timedelta(hours=16))])        # machine 8: queued
    state = _state(mt.build_blocks(None, cop, None, NOW), [6, 7, 8, 9])
    assert state[6] == ("empty", 0)                           # everything dyed -> red, like a machine with nothing
    assert state[7] == ("working", 1)
    assert state[8] == ("working", 1)                         # a queued colour keeps the machine working
    assert state[9] == ("empty", 0)                           # nothing at all
    assert {kind for kind, _left in state.values()} <= {"working", "empty"}


def test_the_page_code_has_no_finished_machine_state_left():
    source = inspect.getsource(MachineTimelineTab)
    assert '"working" if left else "finished"' not in source and "✔ finished" not in source
    assert "grey = all" not in source


# ------------------------------------------------------------------ speed
def test_thousands_of_old_blocks_do_not_slow_the_build():
    count = 5000
    codes = ("3305", "3301", "3302", "3303", "3304", "3306", "3307", "3308", "3309", "3310")
    starts = [NOW - timedelta(days=30 + index % 300, hours=12) for index in range(count)]
    cop = pd.DataFrame({"bagno": [str(1000 + index) for index in range(count)],
                        "machine": [codes[index % 10] for index in range(count)],
                        "batch_start": starts, "batch_end": [start + timedelta(hours=12) for start in starts]})
    sit = _sit(list(cop["bagno"]))
    started = time.perf_counter()
    blocks = mt.build_blocks(sit, cop, None, NOW)
    elapsed = time.perf_counter() - started
    assert blocks.empty                                       # every one of them ended long ago
    assert elapsed < 1.0, f"{elapsed:.2f}s"


# ------------------------------------------------------------------ Tk: the machine table of both pages
@pytest.fixture()
def root():
    try:
        window = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    yield window
    window.destroy()


def _pump(window, seconds):
    end = time.time() + seconds
    while time.time() < end:
        window.update()
        time.sleep(0.01)


def _find(widget, cls):
    for child in widget.winfo_children():
        if isinstance(child, cls):
            return child
        found = _find(child, cls)
        if found:
            return found
    return None


def _labels(widget):
    texts = []
    for child in widget.winfo_children():
        if isinstance(child, tk.Label):
            texts.append(child.cget("text"))
        texts.extend(_labels(child))
    return texts


def _utc_now():
    return pd.Timestamp.now(tz="UTC")


def _utc_cop(rows):
    """rows: (bagno, machine, start offset, end offset) relative to the real UTC clock."""
    now = _utc_now()
    return pd.DataFrame({"bagno": [r[0] for r in rows], "machine": [r[1] for r in rows],
                         "batch_start": [now + r[2] for r in rows], "batch_end": [now + r[3] for r in rows]})


def _page_with(root, cop, sit):
    page = ttk.Frame(root)
    page.situazione_tab = SimpleNamespace(loaded_frames={"copertura": cop}, current_df=sit,
                                          _data_revision=1, _copertura_revision=1)
    return page


def test_overview_machine_window_is_empty_when_everything_on_the_machine_is_dyed(root):
    cop = _utc_cop([("100", "3309", -pd.Timedelta(days=2), -pd.Timedelta(days=1))])
    sit = _sit(["100"])
    page = _page_with(root, cop, sit)
    OverviewTab._open_machine_schedule(page, 3, situazione.build_active_machine_schedule(sit, cop))
    _pump(root, 0.2)
    window = [w for w in page.winfo_children() if isinstance(w, tk.Toplevel)][-1]
    assert _find(window, ttk.Treeview).get_children() == ()
    window.destroy()


def test_an_open_machine_window_drops_a_colour_when_its_dyeing_ends(root, monkeypatch):
    monkeypatch.setattr(overview_tab, "MACHINE_WINDOW_TICK_MS", 100)
    cop = _utc_cop([("100", "3309", -pd.Timedelta(hours=11), pd.Timedelta(seconds=1.5)),       # ends in a moment
                    ("101", "3309", pd.Timedelta(hours=1), pd.Timedelta(hours=13))])
    sit = _sit(["100", "101"])
    page = _page_with(root, cop, sit)
    queue = situazione.build_active_machine_schedule(sit, cop)
    assert list(queue["bagno"]) == ["100", "101"]
    OverviewTab._open_machine_schedule(page, 3, queue)
    _pump(root, 0.2)
    window = [w for w in page.winfo_children() if isinstance(w, tk.Toplevel)][-1]
    tree = _find(window, ttk.Treeview)
    assert len(tree.get_children()) == 2
    _pump(root, 3.0)                                          # the first colour ends -> the next tick removes it
    bagni = [tree.item(item, "values")[tree["columns"].index("bagno")] for item in tree.get_children()]
    assert bagni == ["101"]
    window.destroy()
    _pump(root, 0.3)                                          # the tick of a closed window must not raise


def test_the_machine_card_shows_zero_colours_when_all_are_dyed(root):
    cop = _utc_cop([("100", "3309", -pd.Timedelta(days=2), -pd.Timedelta(days=1)),
                    ("200", "3305", -pd.Timedelta(hours=1), pd.Timedelta(hours=11))])
    sit = _sit(["100", "200"])

    class Page(ttk.Frame):
        CARD_GRID_COLUMNS = OverviewTab.CARD_GRID_COLUMNS
        _add_machine_summary = OverviewTab._add_machine_summary
        _open_machine_schedule = OverviewTab._open_machine_schedule

    page = Page(root)
    page.situazione_tab = SimpleNamespace(loaded_frames={"copertura": cop}, current_df=sit,
                                          _data_revision=1, _copertura_revision=1)
    page._cards_frame = ttk.Frame(page)
    page._cards_frame.grid()
    page._add_machine_summary(sit)
    texts = _labels(page._cards_frame)
    assert texts.count("0 colori") == 9 and texts.count("1 colori") == 1   # machine 3 is empty like the 8 unused ones


def test_timeline_machine_table_is_built_from_the_active_queue(root):
    cop = _utc_cop([("100", "3309", -pd.Timedelta(days=2), -pd.Timedelta(days=1))])
    sit = _sit(["100"])
    opened = []
    page = SimpleNamespace(
        _open_machine_schedule=lambda machine, schedule: opened.append((machine, schedule)),
        situazione_tab=SimpleNamespace(current_df=sit, loaded_frames={"copertura": cop}),
    )
    MachineTimelineTab._open_machine(page, 3)
    machine, schedule = opened[0]
    assert machine == 3 and schedule.empty                    # same rule as the Overview: nothing left on M3


# ------------------------------------------------------------------ Tk: the real application
def test_timeline_legend_and_labels_no_longer_talk_about_finished_machines(start_app):
    app, errors, _shown = start_app()
    assert errors == []
    startup._visit_every_tab(app)
    legend = app._timeline_tab._legend.cget("text").casefold()
    assert "finished" not in legend and "done" not in legend and "grey = all" not in legend
    assert "no colours left" in legend


# ------------------------------------------------------------------ the "In Q.C" ticket
def _qc_sit():
    return pd.DataFrame({
        "bagno": ["1", "2", "3", "4", "5", "6"],
        "partita": ["P1", "P2", "P3", "P4", "P5", "P6"],
        "cliente": ["A"] * 6, "codice": [f"T{i}" for i in range(6)], "colore": [f"C{i}" for i in range(6)],
        "cq": ["OO", "OO", "OO", "OO", "OO", "PC"],
        "new_comment": ["C.Q", "C.Q", "IN MACC.", "IN MACC.", "Spedita", "C.Q"],
        "data_uscita": ["", "", "", "2026-11-19", "", ""],
        "days_in_qc": ["1", "9", "", "", "", "2"],
    })


def test_qc_queue_holds_every_colour_in_cq_not_only_the_late_ones():
    result = situazione.build_qc_queue(_qc_sit())
    assert list(result["bagno"]) == ["1", "2"]               # 1 day and 9 days alike; cq != OO (row 6) stays out


def test_qc_queue_adds_colours_that_just_finished_on_a_machine():
    result = situazione.build_qc_queue(_qc_sit(), {"1", "3", "4", "5"})
    # 3: finished on the machine, End Prod. not in yet -> joins.  4: already invoiced.  5: shipped.
    assert list(result["bagno"]) == ["1", "2", "3"]


def test_qc_queue_without_finished_machines_and_with_empty_input():
    assert list(situazione.build_qc_queue(_qc_sit(), set())["bagno"]) == ["1", "2"]
    assert situazione.build_qc_queue(pd.DataFrame()).empty
    assert situazione.build_qc_queue(None).empty


def test_qc_queue_is_a_copy_and_never_changes_the_situazione():
    sit = _qc_sit()
    before = sit.copy()
    queue = situazione.build_qc_queue(sit, {"3"})
    queue["bagno"] = "x"
    pd.testing.assert_frame_equal(sit, before)


def test_the_qc_card_opens_a_ticket_with_a_bagno_column_and_follows_the_machines(start_app):
    app, errors, _shown = start_app()
    assert errors == []
    overview = app._overview_tab
    situation = app._situazione_tab
    situation.current_df = _qc_sit()
    situation.loaded_frames = dict(getattr(situation, "loaded_frames", {}))
    situation.loaded_frames["copertura"] = _utc_cop([("3", "3309", -pd.Timedelta(hours=11), pd.Timedelta(hours=2))])
    overview.refresh(force=True)

    def card_value():
        labels = [w for w in overview._cards_frame.winfo_children()]
        for card in labels:
            texts = [c.cget("text") for c in card.winfo_children() if isinstance(c, ttk.Label)]
            if texts and texts[0] == "⚠️ In Q.C":
                return card, texts[1]
        raise AssertionError("no In Q.C card")

    card, value = card_value()
    assert value == "2"                                       # bagno 3 is still on the machine
    # the machine finishes: the next tick moves it to the C.Q ticket
    situation.loaded_frames["copertura"] = _utc_cop([("3", "3309", -pd.Timedelta(hours=13), -pd.Timedelta(hours=1))])
    overview._refresh_machine_cards_if_a_colour_finished()
    card, value = card_value()
    assert value == "3"
    for child in card.winfo_children():
        child.event_generate("<Button-1>")
        break
    app.update()
    tickets = [w for w in overview.winfo_children() if isinstance(w, tk.Toplevel)]
    tree = _find(tickets[-1], ttk.Treeview)
    assert "bagno" in tree["columns"] and len(tree.get_children()) == 3
    tickets[-1].destroy()


def test_overview_no_longer_shows_the_ritardo_consegna_ticket(start_app):
    app, errors, _shown = start_app()
    assert errors == []
    overview = app._overview_tab
    overview.refresh(force=True)

    labels = []
    for card in overview._cards_frame.winfo_children():
        labels.extend(
            child.cget("text") for child in card.winfo_children()
            if isinstance(child, ttk.Label)
        )
    assert not any("Ritardo Consegna" in str(label) for label in labels)


def test_critical_colors_card_is_red_when_populated_and_normal_when_empty(start_app):
    app, errors, _shown = start_app()
    assert errors == []
    overview = app._overview_tab
    situation = app._situazione_tab
    today = pd.Timestamp.now().normalize()
    situation.current_df = pd.DataFrame([{
        "cliente": "MED", "codice": "R01", "colore": "RED", "ordine": "100", "riga": "1",
        "rocche": 12, "consegna": today + pd.Timedelta(days=1), "delivery_date": "",
        "new_comment": "in production", "data_uscita": "", "cq": "OO", "bagno": "B1", "mc": "3301",
    }])
    overview.refresh(force=True)

    def critical_card():
        return next(
            card for card in overview._cards_frame.winfo_children()
            if any(isinstance(child, ttk.Label) and child.cget("text") == "🔴 Colori critici"
                   for child in card.winfo_children())
        )

    card = critical_card()
    style = ttk.Style(app)
    assert card.winfo_children()[1].cget("text") == "1"
    assert card.cget("style") == "Overview.CriticalCard.TFrame"
    assert style.lookup("Overview.CriticalCard.TFrame", "background") == "#fee2e2"
    assert style.lookup("Overview.CriticalCardTitle.TLabel", "background") == "#fee2e2"
    assert style.lookup("Overview.CriticalCardValue.TLabel", "background") == "#fee2e2"

    situation.current_df = pd.DataFrame()
    overview.refresh(force=True)
    card = critical_card()
    assert card.winfo_children()[1].cget("text") == "0"
    assert card.cget("style") == "Overview.Card.TFrame"


def test_other_overview_alert_cards_follow_the_same_red_when_populated_rule(start_app, monkeypatch):
    app, errors, _shown = start_app()
    assert errors == []
    overview = app._overview_tab
    situation = app._situazione_tab
    today = pd.Timestamp.now().normalize()
    situation.current_df = pd.DataFrame([{
        "cliente": "ELVY", "articolo": "A1", "titolo": "Cotton", "codice": "C1", "colore": "RED",
        "partita": "P1", "ordine": "O1", "riga": 1, "rocche": 4,
        "consegna": today + pd.Timedelta(days=1), "delivery_date": today + pd.Timedelta(days=1),
        "new_comment": "Filato", "data_uscita": "", "cq": "OO", "bagno": "B1", "mc": "3301",
        "comment": "PG-X: waiting", "raw_yarn_match": "A1 / L1",
    }])
    monkeypatch.setattr(
        overview_tab.business_logic, "build_qc_queue",
        lambda *_args: pd.DataFrame([{"colore": "RED"}]),
    )
    monkeypatch.setattr(
        overview_tab, "price_error_card",
        lambda _df: (pd.DataFrame([{"colore": "RED"}]), 1),
    )
    monkeypatch.setattr(
        overview, "_price_change_df",
        lambda: pd.DataFrame([{"CLARTICOLO": "A1"}]),
        raising=False,
    )
    overview.refresh(force=True)

    alert_titles = {
        "⚠️ In Q.C", f"📅 Elvy: entro {overview_tab.DELIVERY_ALERT_DAYS} giorni",
        "💲 Errori Prezzo — colori", "⚠ Price Changes",
    }

    def card_for(title):
        return next(
            card for card in overview._cards_frame.winfo_children()
            if any(isinstance(child, ttk.Label) and child.cget("text") == title
                   for child in card.winfo_children())
        )

    for title in alert_titles:
        assert card_for(title).cget("style") == "Overview.CriticalCard.TFrame"

    situation.current_df = pd.DataFrame()
    monkeypatch.setattr(
        overview_tab.business_logic, "build_qc_queue",
        lambda *_args: pd.DataFrame(),
    )
    monkeypatch.setattr(
        overview_tab, "price_error_card",
        lambda _df: (pd.DataFrame(), 0),
    )
    monkeypatch.setattr(overview, "_price_change_df", lambda: pd.DataFrame(), raising=False)
    overview.refresh(force=True)

    for title in alert_titles:
        assert card_for(title).cget("style") == "Overview.Card.TFrame"


def test_dyeing_ticket_matches_running_and_queued_bagni_after_the_timeline_red_line():
    situation = pd.DataFrame([
        {"bagno": "S940", "new_comment": "IN MACC."},
        {"bagno": "S941", "new_comment": "PROD.21/11/2026"},
        {"bagno": "S942", "new_comment": ""},
        {"bagno": "S943", "new_comment": "PROD.22/12/2026", "cq": "OO", "data_uscita": ""},
        {"bagno": "S944", "new_comment": "C.Q"},
    ])
    copertura = _cop([
        ("0940", "3304", NOW - timedelta(hours=1), NOW + timedelta(hours=1)),
        ("S941", "3304", NOW + timedelta(hours=2), NOW + timedelta(hours=3)),
        ("S942", "3304", NOW + timedelta(hours=4), NOW + timedelta(hours=5)),
        ("S943", "3304", NOW - timedelta(hours=4), NOW - timedelta(hours=2)),
        ("S944", "3304", NOW + timedelta(hours=6), NOW + timedelta(hours=7)),
    ])
    blocks = mt.build_blocks(situation, copertura, now=NOW)
    ticket = overview_tab.build_dyeing_ticket_frame(situation, blocks)
    timeline_status = {
        situazione.bagno_key(row.bagno): row.status
        for row in blocks.itertuples(index=False)
    }

    assert ticket["bagno"].tolist() == ["S940", "S941", "S942"]
    assert timeline_status["940"] == "running"
    assert timeline_status["941"] == "queued"
    normal_rows = ticket[ticket["new_comment"] != "Check"]
    assert {
        situazione.bagno_key(bagno) for bagno in normal_rows["bagno"]
    } == {"940", "941"}
    assert all(
        timeline_status[situazione.bagno_key(row.bagno)] in {"running", "queued"}
        for row in normal_rows.itertuples(index=False)
    )
    assert ticket.set_index("bagno").loc["S942", "new_comment"] == "Check"
    completed = situazione.completed_bagno_keys(copertura, NOW)
    qc_queue = situazione.build_qc_queue(situation, completed)
    assert "S943" not in set(ticket["bagno"])
    assert "S943" in set(qc_queue["bagno"])


def test_overview_tickets_partition_each_partita_by_its_current_status():
    situation = pd.DataFrame([
        {"partita": "ready-old", "new_comment": "quality complete", "cq": "AA",
         "data_qualita": "2026-11-15", "data_uscita": ""},
        {"partita": "ready-new", "new_comment": "pronto da spedire", "cq": "AA",
         "data_qualita": "2026-11-19", "data_uscita": ""},
        {"partita": "ready-pgx", "new_comment": "pronto da spedire", "cq": "AA",
         "comment": "PG-X-old", "data_qualita": "2026-11-19", "data_uscita": ""},
        {"partita": "filato", "new_comment": "Filato", "comment": "PG-X"},
        {"partita": "qc-text", "new_comment": "C.Q", "cq": "OO", "data_uscita": ""},
        {"partita": "qc-machine", "new_comment": "PROD.20/11/2026", "cq": "OO",
         "bagno": "T100", "data_uscita": ""},
        {"partita": "dyeing-queued", "new_comment": "PROD.25/11/2026", "bagno": "T101"},
        {"partita": "blank", "new_comment": ""},
        {"partita": "unclassified", "new_comment": "Manual follow-up"},
    ])
    copertura = _cop([
        ("T100", "3304", NOW - timedelta(hours=2), NOW - timedelta(hours=1)),
        ("T101", "3304", NOW + timedelta(hours=1), NOW + timedelta(hours=3)),
    ])

    ready, filato, qc, dyeing = overview_tab.build_overview_partita_tickets(
        situation, copertura, now=NOW
    )
    tickets = [ready, filato, qc, dyeing]
    partite = [set(frame["partita"]) for frame in tickets]

    assert partite == [
        {"ready-old", "ready-new", "ready-pgx"},
        {"filato"},
        {"qc-text", "qc-machine"},
        {"dyeing-queued", "blank", "unclassified"},
    ]
    assert sum(overview_tab._partita_count(frame) for frame in tickets) == len(situation)
    assert set.union(*partite) == set(situation["partita"])
    assert all(
        not (partite[left] & partite[right])
        for left in range(len(partite))
        for right in range(left + 1, len(partite))
    )
    assert dyeing.set_index("partita").loc["blank", "new_comment"] == "Check"
    assert dyeing.set_index("partita").loc["unclassified", "new_comment"] == "Check"


def test_da_tingere_ticket_marks_missing_status_rows_red(start_app):
    app, errors, _shown = start_app()
    assert errors == []
    overview = app._overview_tab
    now = datetime.now()
    app._situazione_tab.current_df = pd.DataFrame([
        {"cliente": "MED", "partita": "P940", "bagno": "S940", "new_comment": "IN MACC."},
        {"cliente": "MED", "partita": "P941", "bagno": "S941", "new_comment": ""},
        {"cliente": "MED", "partita": "P942", "bagno": "S942", "new_comment": "PROD.22/12/2026",
         "cq": "OO", "data_uscita": ""},
    ])
    app._situazione_tab.loaded_frames["copertura"] = _cop([
        ("S940", "3304", now - timedelta(hours=1), now + timedelta(hours=1)),
        ("S941", "3304", now + timedelta(hours=2), now + timedelta(hours=3)),
        ("S942", "3304", now - timedelta(hours=4), now - timedelta(hours=2)),
    ])
    overview.refresh(force=True)

    total_card = next(
        card for card in overview._cards_frame.winfo_children()
        if any(isinstance(child, ttk.Label)
               and child.cget("text") == "📋 Totale partite"
               for child in card.winfo_children())
    )
    assert total_card.winfo_children()[1].cget("text") == "3"
    card = next(
        card for card in overview._cards_frame.winfo_children()
        if any(isinstance(child, ttk.Label)
               and child.cget("text") == "🎨 Da Tingere"
               for child in card.winfo_children())
    )
    elvy_card = next(
        card for card in overview._cards_frame.winfo_children()
        if any(isinstance(child, ttk.Label)
               and child.cget("text") == "🎨 Elvy: totale colori"
               for child in card.winfo_children())
    )
    assert card.grid_info()["row"] < elvy_card.grid_info()["row"]
    assert card.grid_info()["column"] == elvy_card.grid_info()["column"]
    assert card.winfo_children()[1].cget("text") == "2"
    qc_card = next(
        card for card in overview._cards_frame.winfo_children()
        if any(isinstance(child, ttk.Label) and child.cget("text") == "⚠️ In Q.C"
               for child in card.winfo_children())
    )
    assert qc_card.winfo_children()[1].cget("text") == "1"
    before = {str(child) for child in overview.winfo_children() if isinstance(child, tk.Toplevel)}
    card.event_generate("<Button-1>")
    app.update()
    ticket = next(
        child for child in overview.winfo_children()
        if isinstance(child, tk.Toplevel) and str(child) not in before
    )
    assert ticket.title() == "Da Tingere"
    tree = _find(ticket, ttk.Treeview)
    assert len(tree.get_children()) == 2
    rows = {
        dict(zip(tree["columns"], tree.item(item, "values")))["bagno"]: item
        for item in tree.get_children()
    }
    assert dict(zip(tree["columns"], tree.item(rows["S940"], "values")))["new_comment"] == "IN MACC."
    assert dict(zip(tree["columns"], tree.item(rows["S941"], "values")))["new_comment"] == "Check"
    assert tree.item(rows["S941"], "tags") == ("check",)
    assert tree.tag_configure("check")["background"] == "#fee2e2"
    ticket.destroy()
