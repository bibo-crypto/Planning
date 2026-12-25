"""The real PRODUZIONE folder upload worker, run twice and then again after a lost merged file."""
from datetime import datetime, time, timedelta
from pathlib import Path

from openpyxl import Workbook, load_workbook

from tests.test_background_uploads import Host, env  # noqa: F401 -- shared harness and fixture
from utility import situazione_db as db
from utility.utils import APP_DATA_DIR


def test_folder_upload_reuses_unchanged_files_with_their_types(env):  # noqa: F811
    folder = env.tmp / "prod"
    folder.mkdir()

    def book(name, title, partita):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = title
        sheet.append(["Machine Name", "Partia Col", "Peso", "Codice", "End", "Rilavorazione", "Theoric Time", "Start time"])
        sheet.append(["MC", partita, 100, "C", datetime(2026, 11, 1, 9), 0, timedelta(hours=2), time(3, 30)])
        workbook.save(folder / name)

    book("a.xlsx", "1-11-2026", 100)
    host = Host()
    host._refresh_after_upload_async = lambda: None

    def upload():
        host._queue_handle_upload("data_prod", str(folder))
        host.drain()
        assert host.callback_errors == []
        assert db.get_upload("data_prod")["status"] == "ok", db.get_upload("data_prod")["message"]

    upload()
    book("b.xlsx", "2-11-2026", 200)
    upload()                                   # a.xlsx now comes from the SQLite snapshot

    merged = Path(APP_DATA_DIR) / "cache" / "PRODUZIONE_MERGED.xlsx"
    rows = list(load_workbook(merged).active.iter_rows(values_only=True))
    assert [row[1] for row in rows[1:]] == ["100", "200"]
    assert rows[1][6] == rows[2][6] and rows[1][7] == rows[2][7]
    assert not isinstance(rows[1][7], str)

    merged.unlink()
    upload()                                   # nothing changed, but the file is rebuilt
    assert merged.is_file()
    assert list(db.load_frame_cache("data_prod")["partita"]) == ["100", "200"]
