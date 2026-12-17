"""The PRODUZIONE figures of the Data Analysis page are stored in SQLite at upload (``produzione_analysis``) and used
when current; the file is the fallback.  File-quality checks are untouched and still read the real file."""
import datetime as dt
import os

import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from calculate.analysis import engine, insights, production_store, readers
from calculate.analysis.settings import make
from tests.test_data_analysis_insights import HEADER, fleet, run
from tests.test_hardening_followups import dfm_db  # noqa: F401  (throw-away SQLite file)

SETTINGS = make()


@pytest.fixture
def db(dfm_db):
    from utility import situazione_db
    return situazione_db


def _write(tmp_path, rows, name="PRODUZIONE.xlsx"):
    path = tmp_path / name
    pd.DataFrame([HEADER] + rows).to_excel(path, header=False, index=False)
    return path


def _rows():
    rows = fleet(n=12) + [run("MC01", redye=True, customer="MED-ETON") for _ in range(4)]
    rows += [run("MC02", start=dt.datetime(2026, 6, 3, 8, 0), customer="EL KAMAL-LETTER 100") for _ in range(6)]
    shifted = run("MC01", customer="MED-CASEY", rgb="MED-CASEY")
    shifted[HEADER.index("Process type")] = "RGB(224/210/175)"
    return rows + [shifted]


def _same(a, b):
    for field in ("runs_total", "runs_used", "runs_excluded", "runs_repaired", "runs_with_times", "runs_time_rebuilt",
                  "runs_blind_bath", "water_rows_excluded", "water_rows_imputed", "redye_signals", "alarms_recorded_from",
                  "first_start", "last_start"):
        assert getattr(a, field) == getattr(b, field), field
    for field in ("machines", "months", "customers", "machines_by_month", "customers_by_month"):
        assert_frame_equal(getattr(a, field), getattr(b, field), check_exact=False)


def test_figures_from_the_stored_snapshot_equal_the_figures_from_the_file(db, tmp_path):
    path = _write(tmp_path, _rows())
    table = readers.read_table("produzione", path)
    assert production_store.refresh_from_file(path) is True
    stored, origin = production_store.production_insights(None, str(path), SETTINGS)       # no table: SQLite only
    assert origin == "SQLite snapshot"
    _same(stored, insights.build_production_insights(table, SETTINGS))
    assert (stored.runs_total, stored.runs_excluded) == (len(_rows()), 1)


def test_the_snapshot_keeps_only_the_columns_the_figures_need(db, tmp_path):
    path = _write(tmp_path, _rows())
    production_store.refresh_from_file(path)
    assert list(db.load_frame_cache(production_store.SNAPSHOT).columns) == list(insights.RUN_COLUMNS)


def test_redye_rules_come_from_the_settings_at_read_time_not_at_upload_time(db, tmp_path):
    rows = [run("MC01") for _ in range(5)]
    rows[0][HEADER.index("Codice")] = "ABC QQ"
    path = _write(tmp_path, rows)
    production_store.refresh_from_file(path)
    plain, _ = production_store.production_insights(None, str(path), SETTINGS)
    custom, _ = production_store.production_insights(None, str(path), make(redye_codice_suffixes=("QQ",)))
    assert sum(plain.redye_signals.values()) == 0
    assert sum(custom.redye_signals.values()) == 1


def test_a_snapshot_is_used_without_the_file_but_not_after_the_file_changed(db, tmp_path):
    path = _write(tmp_path, _rows())
    production_store.refresh_from_file(path)
    assert production_store.load_runs(str(tmp_path / "gone.xlsx")) is not None        # file missing: still usable
    os.utime(path, ns=(1, os.stat(path).st_mtime_ns + 5_000_000_000))                  # the file was replaced
    assert production_store.load_runs(str(path)) is None
    other = _write(tmp_path, _rows(), "OTHER.xlsx")                                    # a different file is registered
    assert production_store.load_runs(str(other)) is None


def test_a_failed_refresh_removes_the_old_snapshot_and_never_raises(db, tmp_path):
    path = _write(tmp_path, _rows())
    production_store.refresh_from_file(path)
    assert production_store.has_snapshot()
    broken = tmp_path / "BROKEN.xlsx"
    broken.write_text("not a workbook", encoding="utf-8")
    assert production_store.refresh_from_file(broken) is False
    assert not production_store.has_snapshot()                  # never the figures of an older file


def test_a_table_without_machine_and_weight_stores_nothing(db, tmp_path):
    path = tmp_path / "X.xlsx"
    pd.DataFrame([["Start", "Cliente", "Codice"], ["x", "y", "z"]]).to_excel(path, header=False, index=False)
    assert production_store.refresh_from_file(path) is False and not production_store.has_snapshot()


def test_the_engine_reads_the_snapshot_when_the_file_is_not_on_this_computer(db, tmp_path):
    path = _write(tmp_path, _rows())
    production_store.refresh_from_file(path)
    state = engine.ProgramState()                              # no stored file paths at all
    report = engine.run_analysis(state=state, settings=SETTINGS)
    assert report.insights is not None and report.insights_origin == "SQLite snapshot"
    assert report.insights.runs_total == len(_rows())
    assert "produzione.insights" in report.checks_run


def test_the_engine_reads_the_file_when_there_is_no_current_snapshot(db, tmp_path):
    path = _write(tmp_path, _rows())
    state = engine.ProgramState(paths={"produzione": str(path)})
    report = engine.run_analysis(state=state, settings=SETTINGS)
    assert report.insights_origin == "file" and report.insights.runs_total == len(_rows())


def test_the_engine_prefers_the_file_when_it_changed_after_the_snapshot(db, tmp_path):
    path = _write(tmp_path, _rows())
    production_store.refresh_from_file(path)
    _write(tmp_path, _rows() + [run("MC03") for _ in range(3)])        # same name, more runs, new mtime
    os.utime(path, ns=(1, os.stat(path).st_mtime_ns + 5_000_000_000))
    report = engine.run_analysis(state=engine.ProgramState(paths={"produzione": str(path)}), settings=SETTINGS)
    assert report.insights_origin == "file" and report.insights.runs_total == len(_rows()) + 3


def test_with_neither_file_nor_snapshot_there_are_no_figures_and_no_check(db):
    report = engine.run_analysis(state=engine.ProgramState(), settings=SETTINGS)
    assert report.insights is None and "produzione.insights" not in report.checks_run


# ------------------------------------------------------------------ upload hook
class _Row:
    def set_status(self, *_a):
        pass


def test_a_produzione_upload_stores_the_analysis_snapshot_before_it_is_recorded_ok(db, tmp_path, monkeypatch):
    from gui.tabs import situazione_sources as sources

    path = _write(tmp_path, _rows())
    seen = {}
    real_upload = db.save_upload

    def spy(key, *a, **k):
        seen["snapshot_when_ok"] = production_store.has_snapshot()
        return real_upload(key, *a, **k)

    class Tab(sources.SituationSourcesMixin):
        source_rows = {"data_prod": _Row()}
        loaded_frames = {}
        _copertura_revision = 0

        def _save_shared_prod(self, _path):
            pass

    monkeypatch.setitem(sources.data_loaders.LOADERS, "data_prod", ("P", lambda p: (pd.DataFrame({"a": [1]}), [])))
    monkeypatch.setattr(sources.db, "save_upload", spy)
    monkeypatch.setattr(sources, "save_source", lambda *a, **k: None)
    Tab()._handle_upload("data_prod", str(path))
    assert seen["snapshot_when_ok"] is True
    assert db.get_upload("data_prod")["status"] == "ok"


def test_a_failing_analysis_copy_does_not_fail_the_produzione_upload(db, tmp_path, monkeypatch):
    from gui.tabs import situazione_sources as sources

    path = tmp_path / "PRODUZIONE.xlsx"
    path.write_text("not a workbook", encoding="utf-8")        # the loader (patched) reads it fine, the analysis cannot

    class Tab(sources.SituationSourcesMixin):
        source_rows = {"data_prod": _Row()}
        loaded_frames = {}
        _copertura_revision = 0

        def _save_shared_prod(self, _path):
            pass

    monkeypatch.setitem(sources.data_loaders.LOADERS, "data_prod", ("P", lambda p: (pd.DataFrame({"a": [1]}), [])))
    monkeypatch.setattr(sources, "save_source", lambda *a, **k: None)
    Tab()._handle_upload("data_prod", str(path))
    assert db.get_upload("data_prod")["status"] == "ok" and not production_store.has_snapshot()


def test_snapshot_save_failure_keeps_upload_ok_and_removes_the_previous_snapshot(db, tmp_path, monkeypatch):
    from gui.tabs import situazione_sources as sources

    old_path = _write(tmp_path, _rows(), "OLD_PRODUZIONE.xlsx")
    assert production_store.refresh_from_file(old_path)
    assert production_store.has_snapshot()
    path = _write(tmp_path, _rows())
    real_save = db.save_frame_cache

    def fail_analysis_snapshot(name, *args, **kwargs):
        if name == production_store.SNAPSHOT:
            raise OSError("simulated snapshot write failure")
        return real_save(name, *args, **kwargs)

    class Tab(sources.SituationSourcesMixin):
        source_rows = {"data_prod": _Row()}
        loaded_frames = {}
        _copertura_revision = 0

        def _save_shared_prod(self, _path):
            pass

    monkeypatch.setitem(sources.data_loaders.LOADERS, "data_prod", ("P", lambda p: (pd.DataFrame({"a": [1]}), [])))
    monkeypatch.setattr(sources.db, "save_frame_cache", fail_analysis_snapshot)
    monkeypatch.setattr(sources, "save_source", lambda *a, **k: None)
    Tab()._handle_upload("data_prod", str(path))

    assert db.get_upload("data_prod")["status"] == "ok"
    assert not production_store.has_snapshot()


def test_other_sources_do_not_build_an_analysis_snapshot(db, tmp_path):
    from gui.tabs import situazione_sources as sources
    sources._store_production_analysis("wincoint", str(tmp_path / "x.xlsx"))
    assert not production_store.has_snapshot()
