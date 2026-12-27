"""The Overview page shows the PRODUZIONE folder or file whichever button uploaded it."""
import types

from gui.tabs.overview_tab import OverviewTab
from parsers import prod_lookup
from utility import file_cache, path_manager


class _Label:
    text = "No PRODUZIONE file or folder selected"

    def config(self, text, **_kwargs):
        self.text = text


def _shown(page):
    OverviewTab.refresh_produzione_path(page)
    return page._lbl_produzione_folder.text


def test_folder_then_single_file_uploads_reach_the_overview_label(tmp_path, monkeypatch):
    monkeypatch.setattr(file_cache, "CACHE_DIR", tmp_path / "settings")
    monkeypatch.setattr(prod_lookup, "CACHE_FILE", tmp_path / "settings" / "prod_file_cache.json")
    folder = tmp_path / "monthly"
    folder.mkdir()
    merged, single = tmp_path / "PRODUZIONE_MERGED.xlsx", tmp_path / "one.xlsx"
    merged.write_bytes(b"x")
    single.write_bytes(b"x")
    page = types.SimpleNamespace(_lbl_produzione_folder=_Label(), _produzione_folder=None)

    prod_lookup.save_prod_cache(merged, source_folder=folder)     # another page uploaded a folder
    assert _shown(page) == str(folder)

    prod_lookup.save_prod_cache(str(merged))                      # startup path mirroring keeps the folder
    for key in ("data_prod", "produzione"):                       # the path store writes the same file
        path_manager.save_source(key, merged)
    assert _shown(page) == str(folder)

    prod_lookup.save_prod_cache(single)                           # a single file replaces it
    assert _shown(page) == str(single)
