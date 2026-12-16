"""SQLite sync: a source is recorded as an ``ok`` upload only after its snapshot is really stored, and a
multi-snapshot import (DFM) is all-or-nothing.  Only the cases fixed by this change are covered here."""
import pandas as pd
import pytest

from tests.test_hardening_followups import _DFM_ROWS, _dfm_workbook, dfm_db  # noqa: F401  (dfm_db is a fixture)


class _Row:
    """Stand-in for a source row widget (no Tk needed)."""

    def __init__(self):
        self.status = None

    def set_status(self, ok, text):
        self.status = (ok, text)

    def winfo_exists(self):
        return True


class _SyncThread:
    def __init__(self, target, args=(), name=None, daemon=None):
        self._target, self._args = target, args

    def start(self):
        self._target(*self._args)


@pytest.fixture
def db(dfm_db):
    from utility import situazione_db
    return situazione_db


@pytest.fixture
def tab(monkeypatch):
    """A SituationSourcesMixin object with just the attributes the fixed methods touch; UI work runs inline."""
    from gui.tabs import situazione_sources as sources

    class Tab(sources.SituationSourcesMixin):
        def __init__(self):
            self.source_rows = {k: _Row() for k in ("copertura", "wincoint", "uscita", "qualita", "data_prod", "dfm")}
            self.codes_row = _Row()
            self.listini_row = _Row()
            self.loaded_frames = {}
            self._copertura_revision = 0
            self._other_shared_syncing = False
            self._shared_source_paths = {}
            self._startup_restore_in_progress = False
            self._startup_snapshot_current = False
            self._shared_syncing = False
            self._shared_sync_thread = None
            self._shared_dfm_path = ""
            self._shared_prod_path = ""
            self._shared_sync_attempted_path = ""
            self._on_shared_cache_changed = None
            self.idle_calls = 0

        def after_idle(self, _callback):
            self.idle_calls += 1               # do not recurse into the sync again

    monkeypatch.setattr(sources, "post_to_ui", lambda _w, cb, *a, **k: cb(*a))
    monkeypatch.setattr(sources.threading, "Thread", _SyncThread)
    return Tab()


def _frame(n=3):
    return pd.DataFrame({"A": list(range(n)), "B": [f"x{i}" for i in range(n)]})


def _break_snapshots(monkeypatch, db):
    def boom(*_a, **_k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(db, "save_frame_cache", boom)


# ------------------------------------------------------------------ save_frame_caches
def test_save_frame_caches_stores_everything_in_one_transaction(db):
    result = db.save_frame_caches([("one", _frame(2), None), ("two", _frame(3), None)])
    assert result == {"one": True, "two": True}
    assert len(db.load_frame_cache("one")) == 2 and len(db.load_frame_cache("two")) == 3
    assert db.save_frame_caches([("one", _frame(2), None)]) == {"one": False}      # identical content: only metadata


def test_save_frame_caches_is_all_or_nothing(db, monkeypatch):
    db.save_frame_caches([("one", _frame(2), None)])
    real = db._write_snapshot

    def failing_second(conn, name, frame, path=None):
        if name == "two":
            raise RuntimeError("boom")
        return real(conn, name, frame, path)

    monkeypatch.setattr(db, "_write_snapshot", failing_second)
    with pytest.raises(RuntimeError):
        db.save_frame_caches([("one", _frame(9), None), ("two", _frame(3), None)])
    assert len(db.load_frame_cache("one")) == 2          # the first snapshot was rolled back with the second
    assert db.load_frame_cache("two") is None


def test_save_frame_cache_keeps_its_single_snapshot_behaviour(db):
    assert db.save_frame_cache("solo", _frame(2)) is True
    assert db.save_frame_cache("solo", _frame(2)) is False
    assert db.save_frame_cache("solo", None) is False
    assert db.save_frame_cache("solo", _frame(4)) is True and len(db.load_frame_cache("solo")) == 4


# ------------------------------------------------------------------ DFM workbook
def test_dfm_workbook_failure_leaves_every_snapshot_and_cache_as_before(dfm_db, db, monkeypatch):
    from parsers import dfm_lookup

    dfm_lookup.save_dfm_workbook(_dfm_workbook(dfm_db / "DFM.xlsx", _DFM_ROWS))
    before_pairs = set(dfm_lookup.load_dfm_pairs())
    before_c010 = list(dfm_lookup.load_dfm_cache("C010")["entries"])
    before_upload = db.get_upload("dfm")

    real = db._write_snapshot

    def failing_pairs(conn, name, frame, path=None):
        if name == dfm_lookup._PAIRS_SNAPSHOT:           # the LAST snapshot of the import fails
            raise RuntimeError("disk full")
        return real(conn, name, frame, path)

    monkeypatch.setattr(db, "_write_snapshot", failing_pairs)
    newer = _dfm_workbook(dfm_db / "DFM2.xlsx", [("C010027S", "9999", "MED-9999", "NE 40/1", "03/03/2026")])
    with pytest.raises(RuntimeError):
        dfm_lookup.save_dfm_workbook(newer)

    assert dfm_lookup.load_dfm_pairs() == before_pairs                       # memory untouched
    assert dfm_lookup.load_dfm_cache("C010")["entries"] == before_c010
    monkeypatch.setattr(db, "_write_snapshot", real)
    dfm_lookup._ACTIVE_DFM_CACHE.clear()
    dfm_lookup._ACTIVE_DFM_PAIRS = None
    assert dfm_lookup.load_dfm_cache("C010")["entries"] == before_c010       # SQLite untouched: no half import
    assert dfm_lookup.load_dfm_pairs() == before_pairs
    assert db.get_upload("dfm") == before_upload                             # and no new ok upload was recorded


def test_dfm_workbook_success_refreshes_memory_only_after_the_commit(dfm_db, db):
    from parsers import dfm_lookup

    path = _dfm_workbook(dfm_db / "DFM.xlsx", _DFM_ROWS)
    counts = dfm_lookup.save_dfm_workbook(path)
    assert counts == {"C130": 1, "C170": 1, "C010": 1, "C011": 1}
    assert dfm_lookup._ACTIVE_DFM_CACHE["C010"]["entries"][0]["articolo"] == "C010027S"
    assert ("X999001S", "55") in dfm_lookup._ACTIVE_DFM_PAIRS
    assert db.get_upload("dfm")["status"] == "ok"


def test_failed_dfm_import_is_recorded_as_error_and_shown_on_the_row(tab, db, monkeypatch, tmp_path):
    from gui.tabs import situazione_sources as sources

    path = tmp_path / "DFM.xlsx"
    path.write_text("x", encoding="utf-8")
    monkeypatch.setattr(sources, "save_dfm_workbook", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no space")))
    tab._save_shared_dfm(path)
    upload = db.get_upload("dfm")
    assert upload["status"] == "error" and "no space" in upload["message"]
    assert tab.source_rows["dfm"].status[0] is False
    assert tab._shared_dfm_path == ""                  # not marked as synced


# ------------------------------------------------------------------ _handle_upload
def test_handle_upload_records_error_not_ok_when_the_snapshot_cannot_be_saved(tab, db, monkeypatch, tmp_path):
    from gui.tabs import situazione_sources as sources

    monkeypatch.setitem(sources.data_loaders.LOADERS, "wincoint", ("Wincoint", lambda p: (_frame(), [])))
    _break_snapshots(monkeypatch, db)
    f = tmp_path / "wincoint.xlsx"
    f.write_text("x", encoding="utf-8")
    tab.loaded_frames["wincoint"] = _frame(1)           # an older frame must not stay as if the upload worked
    tab._handle_upload("wincoint", str(f))
    assert db.get_upload("wincoint")["status"] == "error"
    assert "wincoint" not in tab.loaded_frames
    assert tab.source_rows["wincoint"].status[0] is False


def test_handle_upload_still_records_ok_when_the_snapshot_is_saved(tab, db, monkeypatch, tmp_path):
    from gui.tabs import situazione_sources as sources

    monkeypatch.setitem(sources.data_loaders.LOADERS, "wincoint", ("Wincoint", lambda p: (_frame(), [])))
    monkeypatch.setattr(sources, "save_source", lambda *a, **k: None)
    f = tmp_path / "wincoint.xlsx"
    f.write_text("x", encoding="utf-8")
    tab._handle_upload("wincoint", str(f))
    assert db.get_upload("wincoint")["status"] == "ok"
    assert len(db.load_frame_cache("wincoint")) == 3 and len(tab.loaded_frames["wincoint"]) == 3


# ------------------------------------------------------------------ restores that used to log ok without a snapshot
def _restore_remaining(tab, monkeypatch, tmp_path, keys):
    from gui.tabs import situazione_sources as sources

    files = {}
    for key in keys:
        files[key] = tmp_path / f"{key}.xlsx"
        files[key].write_text("x", encoding="utf-8")
        monkeypatch.setitem(sources.data_loaders.LOADERS, key, (key, lambda p: (_frame(), [])))
    monkeypatch.setattr(sources, "source_path", lambda key, existing_only=False: files.get(key))
    return files


def test_restored_shared_sources_save_their_snapshot_before_the_ok_upload(tab, db, monkeypatch, tmp_path):
    keys = ("copertura", "wincoint", "uscita", "qualita")
    _restore_remaining(tab, monkeypatch, tmp_path, keys)
    tab.sync_remaining_shared_sources()
    for key in keys:
        assert db.get_upload(key)["status"] == "ok"
        assert len(db.load_frame_cache(key)) == 3        # the snapshot exists, not just the log row
        assert key in tab.loaded_frames


def test_restored_shared_sources_without_a_saved_snapshot_are_not_recorded_ok(tab, db, monkeypatch, tmp_path):
    keys = ("wincoint", "uscita")
    _restore_remaining(tab, monkeypatch, tmp_path, keys)
    _break_snapshots(monkeypatch, db)
    tab.sync_remaining_shared_sources()
    for key in keys:
        assert db.get_upload(key) is None                # no ok row without a snapshot
        assert key not in tab.loaded_frames
        assert key not in tab._shared_source_paths


def test_a_failed_snapshot_is_not_retried_in_a_loop_but_a_new_path_is(tab, db, monkeypatch, tmp_path):
    from gui.tabs import situazione_sources as sources

    files = _restore_remaining(tab, monkeypatch, tmp_path, ("wincoint",))
    calls = []
    monkeypatch.setitem(sources.data_loaders.LOADERS, "wincoint", ("w", lambda p: (calls.append(p), (_frame(), []))[1]))
    _break_snapshots(monkeypatch, db)
    for _ in range(4):
        tab.sync_remaining_shared_sources()
    assert len(calls) == 1
    new = tmp_path / "wincoint2.xlsx"
    new.write_text("x", encoding="utf-8")
    files["wincoint"] = new
    tab.sync_remaining_shared_sources()
    assert len(calls) == 2


def _prod_setup(tab, monkeypatch, tmp_path):
    from gui.tabs import situazione_sources as sources

    prod = tmp_path / "prod.xlsx"
    prod.write_text("x", encoding="utf-8")
    monkeypatch.setattr(sources, "load_dfm_cache", lambda: {"source_path": ""})
    monkeypatch.setattr(sources, "load_prod_cache", lambda: {"source_path": str(prod)})
    monkeypatch.setattr(sources.data_loaders, "load_data_prod", lambda p: (_frame(), []))
    return prod


def test_shared_produzione_async_restore_saves_the_snapshot_first(tab, db, monkeypatch, tmp_path):
    _prod_setup(tab, monkeypatch, tmp_path)
    tab.sync_shared_async()
    assert db.get_upload("data_prod")["status"] == "ok"
    assert len(db.load_frame_cache("data_prod")) == 3 and "data_prod" in tab.loaded_frames


def test_shared_produzione_async_restore_without_a_snapshot_is_not_ok(tab, db, monkeypatch, tmp_path):
    _prod_setup(tab, monkeypatch, tmp_path)
    _break_snapshots(monkeypatch, db)
    tab.sync_shared_async()
    assert db.get_upload("data_prod") is None
    assert "data_prod" not in tab.loaded_frames


def test_shared_produzione_sync_without_a_snapshot_is_not_ok(tab, db, monkeypatch, tmp_path):
    _prod_setup(tab, monkeypatch, tmp_path)
    _break_snapshots(monkeypatch, db)
    tab.sync_shared_prod()
    assert db.get_upload("data_prod") is None and "data_prod" not in tab.loaded_frames


def test_shared_produzione_sync_saves_the_snapshot_then_records_ok(tab, db, monkeypatch, tmp_path):
    _prod_setup(tab, monkeypatch, tmp_path)
    tab.sync_shared_prod()
    assert db.get_upload("data_prod")["status"] == "ok"
    assert len(db.load_frame_cache("data_prod")) == 3 and "data_prod" in tab.loaded_frames
