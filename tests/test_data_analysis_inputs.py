"""What the analysis reads from the program itself: upload records, stored paths, Situazione rows, notifications."""
from calculate.analysis import engine
from calculate.analysis.inputs import collect_program_state, parse_stamp
from calculate.analysis.settings import make
from utility import notifications, situazione_db as db, source_hub


def test_upload_info_returns_the_record_of_the_source_or_nothing():
    assert source_hub.upload_info("produzione") == {}
    db.save_upload("data_prod", "PRODUZIONE.xlsx", 6475, "ok", "", file_path="C:/x/PRODUZIONE.xlsx")
    info = source_hub.upload_info("produzione")            # the source key 'produzione' is stored as 'data_prod'
    assert info["file_name"] == "PRODUZIONE.xlsx" and info["row_count"] == 6475 and info["status"] == "ok"
    assert parse_stamp(info["uploaded_at"]) is not None
    assert source_hub.upload_info("no-such-source") == {}


def test_program_state_collects_uploads_notifications_and_leaves_the_data_unchanged():
    db.save_upload("dfm", "DFM.xlsx", 10, "ok", "")
    notifications.add("k1", "Price missing", "msg", "Prezzi", "medium")
    before_uploads, before_alerts = db.get_all_uploads(), notifications.list_all()
    state = collect_program_state()
    assert set(state.paths) == set(source_hub.SOURCES)
    assert state.uploads["dfm"]["file_name"] == "DFM.xlsx"
    assert [n["key"] for n in state.notifications] == ["k1"]
    assert state.unreadable == {}
    assert db.get_all_uploads() == before_uploads and notifications.list_all() == before_alerts


def test_a_failing_read_is_recorded_and_the_other_reads_still_happen(monkeypatch):
    def broken():
        raise OSError("database is locked")

    monkeypatch.setattr(db, "get_all_states", broken)
    state = collect_program_state()
    assert "database is locked" in state.unreadable["situazione"] and state.states is None
    assert set(state.paths) == set(source_hub.SOURCES)


def test_a_full_run_on_an_empty_program_says_what_is_not_loaded_and_does_not_crash():
    report = engine.run_analysis(settings=make())
    assert report.failures == [] and report.unreadable == {}
    not_loaded = {f.source for f in report.findings if f.check.startswith("state.not_loaded.")}
    assert {"dfm", "produzione", "wincoint", "copertura"} <= not_loaded


def test_program_state_holds_the_stored_snapshots_and_the_open_orders(tmp_path, monkeypatch):
    import pandas as pd
    from utility import orders_db, source_manager
    monkeypatch.setattr(orders_db, "DB_PATH", tmp_path / "orders.sqlite3")
    source_manager.save("uscita", pd.DataFrame({"partita": ["100"], "data_uscita": [pd.Timestamp("2026-12-09")]}))
    orders_db.sync_rows(tmp_path / "Create Orders.xlsx", "Orders",
                        [{"Partita Col": "100", "Cliente": "MED", "Consegna": "2026-12-20"},
                         {"Partita Col": "101", "Cliente": "ELVY", "Consegna": "2026-12-22"}], db_path=orders_db.DB_PATH)
    state = collect_program_state()
    assert list(state.frames) == ["uscita"] and state.uscita is state.frames["uscita"] and state.unreadable == {}
    assert sorted(state.orders["Partita Col"]) == ["100", "101"] and set(state.orders["Cliente"]) == {"MED", "ELVY"}
    assert list(state.orders["_sheet"].unique()) == ["Orders"]


def test_no_orders_and_no_snapshots_give_an_empty_but_valid_state(tmp_path, monkeypatch):
    from utility import orders_db
    monkeypatch.setattr(orders_db, "DB_PATH", tmp_path / "empty_orders.sqlite3")
    state = collect_program_state()
    assert state.frames == {} and state.orders is None and state.unreadable == {}
