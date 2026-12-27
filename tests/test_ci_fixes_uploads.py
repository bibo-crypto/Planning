"""Regressions for the CI failures of commit a55dfc4."""
import gc
from datetime import datetime
from pathlib import Path

import pytest
from openpyxl import Workbook

from calculate.analysis import readers
from gui.tabs import situazione_sources
from parsers import prod_lookup, produzione_folder
from tests.test_background_uploads import Host, _frame, _loader, env  # noqa: F401
from utility import file_cache, path_manager
from utility import situazione_db as db


def _produzione(path):
    book = Workbook()
    book.active.title = "1-11-2026"
    book.active.append(["Machine Name", "Partia Col", "Peso", "Codice", "End", "Rilavorazione"])
    book.active.append(["MC", "100", 5, "C", datetime(2026, 11, 1, 8), 0])
    book.save(path)


def test_reading_a_workbook_for_the_analysis_closes_it(tmp_path, monkeypatch):
    """An open handle makes Windows refuse to replace PRODUZIONE_MERGED.xlsx (WinError 5)."""
    path = tmp_path / "p.xlsx"
    _produzione(path)
    closed = []
    original = readers.pd.ExcelFile.close
    monkeypatch.setattr(readers.pd.ExcelFile, "close", lambda self: (closed.append(True), original(self)))
    gc.disable()                      # closing must not depend on the garbage collector
    try:
        readers.read_table("produzione", path)
        assert closed
    finally:
        gc.enable()


def test_a_failed_replace_raises_and_leaves_no_temporary_file(tmp_path, monkeypatch):
    source = tmp_path / "in"
    source.mkdir()
    _produzione(source / "a.xlsx")

    def refuse(self, target):
        raise PermissionError("[WinError 5] Access is denied")

    monkeypatch.setattr(Path, "replace", refuse)
    with pytest.raises(PermissionError):
        produzione_folder.merge_produzione_folder_incremental(source, None, [], tmp_path / "out.xlsx")
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("background", [True, False])
def test_an_upload_is_not_ok_when_the_shared_reference_cannot_be_saved(env, background):  # noqa: F811
    host = Host()
    host._save_shared_prod = lambda *_args: False
    host._refresh_after_upload_async = lambda: None
    env.monkeypatch.setitem(situazione_sources.data_loaders.LOADERS, "data_prod", _loader(_frame()))

    if background:
        host._queue_handle_upload("data_prod", "Prod.xlsx")
        host.drain()
    else:
        host._handle_upload("data_prod", "Prod.xlsx")

    assert db.get_upload("data_prod")["status"] == "error"


def test_saving_the_same_file_again_keeps_the_produzione_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(file_cache, "CACHE_DIR", tmp_path / "settings")
    monkeypatch.setattr(prod_lookup, "CACHE_FILE", tmp_path / "settings" / "prod_file_cache.json")
    merged, single = tmp_path / "merged.xlsx", tmp_path / "one.xlsx"

    assert prod_lookup.save_prod_cache(merged, source_folder=tmp_path) is True
    prod_lookup.save_prod_cache(merged)
    path_manager.save_source("produzione", merged)
    assert prod_lookup.load_prod_cache()["source_folder"] == str(tmp_path)

    prod_lookup.save_prod_cache(single)
    assert not prod_lookup.load_prod_cache().get("source_folder")
