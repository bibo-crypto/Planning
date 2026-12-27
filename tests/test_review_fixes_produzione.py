"""Regression tests for the review of the PRODUZIONE folder import and the category screens."""
import os
from datetime import datetime, time, timedelta

import pytest
from openpyxl import Workbook

from calculate import prezzi
from calculate.analysis import insights
from parsers import produzione_folder as folder_mod
from utility import situazione_db as db

HEADERS = ["Machine Name", "Partia Col", "Peso", "Codice", "Theoric Time", "Actual time"]


def _book(path, title, partita, headers=HEADERS):
    book = Workbook()
    sheet = book.active
    sheet.title = title
    sheet.append(headers)
    sheet.append(["MC", partita, 100, "C", timedelta(hours=2), time(3, 30)][:len(headers)])
    book.save(path)


def test_an_open_workbooks_lock_file_is_ignored(tmp_path):
    _book(tmp_path / "a.xlsx", "1-11-2026", 100)
    (tmp_path / "~$a.xlsx").write_bytes(b"lock")

    _out, frame, summary = folder_mod.merge_produzione_folder(tmp_path, tmp_path.parent / "lock.xlsx")

    assert summary["files"] == 1 and len(frame) == 1


def test_cached_rows_keep_their_types_through_sqlite(tmp_path):
    _book(tmp_path / "a.xlsx", "1-11-2026", 100)
    result = folder_mod.merge_produzione_folder_incremental(tmp_path, None, [], tmp_path.parent / "types.xlsx")
    internal = result[2]

    db.save_frame_cache("test_rows", folder_mod.encode_cached_rows(internal))
    back = folder_mod.decode_cached_rows(db.load_frame_cache("test_rows"))

    for column in ("Theoric Time", "Actual time", "Sheet Date"):
        assert back[column].iloc[0] == internal[column].iloc[0]
        assert not isinstance(back[column].iloc[0], str)


def test_a_new_column_in_every_workbook_does_not_block_the_import(tmp_path):
    out = tmp_path.parent / "columns.xlsx"
    _book(tmp_path / "a.xlsx", "1-11-2026", 100)
    first = folder_mod.merge_produzione_folder_incremental(tmp_path, None, [], out)
    _book(tmp_path / "a.xlsx", "1-11-2026", 100, HEADERS + ["Note"])
    os.utime(tmp_path / "a.xlsx", (1, 1))

    second = folder_mod.merge_produzione_folder_incremental(tmp_path, first[2], first[4], out)

    assert "Note" in second[1].columns


@pytest.mark.parametrize("value, expected", [("1,5", 1.5), ("1,234.5", 1234.5), ("1.234,5", 1234.5)])
def test_weights_with_separators(value, expected):
    assert folder_mod._number(value) == expected


def test_a_numeric_partita_cell_has_no_decimal_tail():
    headers = ["Partia Col", "Peso"]
    rows = folder_mod._expand_rows([[159679.0, 10]], headers, datetime(2026, 1, 1).date())
    assert rows[0][0] == "159679"


def test_assigning_a_category_ends_the_removal(monkeypatch, tmp_path):
    monkeypatch.setattr(prezzi, "_CATEGORY_OVERRIDES_PATH", tmp_path / "over.json")
    monkeypatch.setattr(prezzi, "_CATEGORY_UNASSIGNED_PATH", tmp_path / "unassigned.json")
    prezzi.unassign_article("ART1")

    prezzi.save_category_override("ART1", "COTTON")

    assert "ART1" not in prezzi.load_category_unassigned()
    assert prezzi.category_for_article("ART1")


@pytest.mark.parametrize("name", ["AHMED TEX", "MOHAMED SONS", "AMERICANA", "FABRICA"])
def test_short_customer_codes_are_not_found_inside_other_names(name):
    assert insights.customer_group(name) not in {"MED", "ICA"}


def test_a_folder_upload_on_the_weekly_page_keeps_the_shared_snapshot_layout(tmp_path, monkeypatch):
    """Situazione reads partita/end_prod from "data_prod"; the weekly frame has other columns."""
    tk = pytest.importorskip("tkinter")
    from gui.tabs import situazione_settimana_tab as weekly

    headers = ["Machine Name", "Partia Col", "Peso", "Codice", "End", "Rilavorazione"]
    source = tmp_path / "folder"
    source.mkdir()
    book = Workbook()
    book.active.title = "1-11-2026"
    book.active.append(headers)
    book.active.append(["MC", 159679, 50, "C", datetime(2026, 11, 1, 8, 0), 0])
    book.save(source / "a.xlsx")

    class _Now:
        def __init__(self, target, args=(), **_kwargs):
            self.start = lambda: target(*args)

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        root.withdraw()
        tab = weekly.SettimanaTab(root)
        monkeypatch.setattr(weekly.threading, "Thread", _Now)
        monkeypatch.setattr(weekly, "post_to_ui", lambda _widget, fn, *a, **k: fn(*a))
        remembered = []
        monkeypatch.setattr(tab, "_save_shared_prod", lambda path, folder=None: remembered.append(folder))

        tab._handle_upload("data_prod", str(source))

        # The whole upload has to succeed, not only the first database write.
        assert remembered == [str(source)], tab.source_rows["data_prod"].status_var.get()
        assert db.get_upload("data_prod")["status"] == "ok"
        shared = db.load_frame_cache("data_prod")
        assert list(shared.columns) == ["partita", "end_prod"]
    finally:
        root.destroy()
