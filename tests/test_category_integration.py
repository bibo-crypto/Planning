"""Integration tests for manual category assignments (Master Data > Category Review).

They cover what the unit tests of calculate/prezzi.py cannot: the caches and
notifications that sit between an assignment and the screens that depend on it.
"""
import time

import pandas as pd
import pytest

from calculate import prezzi
from exporters import biglietti_exporter as exporter


def _listini_rows():
    # C010003S is MED-Cottone in the reference map; C010999S is not in it, and only one
    # of its two coloured prices matches MED-Cottone's -> "needs review", not auto-placed.
    rows = []

    def add(article, color, level, price):
        rows.append({"CLARTICOLO": article, "DESCRIZARTICOLOLI": "art " + article, "CLCOLORE": color,
                     "CLDESCR": "col " + color, "LIVELLOLPZ": level, "PREZZOLPZ": price})

    add("C010003S", "00101", 1, 4.0)
    add("C010003S", "00102", 1, 4.5)
    add("C010032S", "00101", 1, 9.0)
    add("C010999S", "00101", 1, 4.0)
    add("C010999S", "00777", 1, 6.0)
    return rows


@pytest.fixture
def listini(tmp_path):
    path = tmp_path / "Listini.xlsx"
    pd.DataFrame(_listini_rows()).to_excel(path, index=False)
    return path


@pytest.fixture
def category_env(tmp_path, monkeypatch):
    """Everything that persists (overrides, SQLite cache, notifications) goes to a temp folder."""
    from utility import notifications, prezzi_cache, prezzi_db, source_manager

    monkeypatch.setattr(prezzi, "_CATEGORY_OVERRIDES_PATH", tmp_path / "settings" / "prezzi_category_overrides.json")
    monkeypatch.setattr(prezzi, "_CATEGORY_ALIASES_PATH", tmp_path / "settings" / "prezzi_category_aliases.json")
    monkeypatch.setattr(prezzi_db, "DB_PATH", tmp_path / "orders.sqlite3")
    monkeypatch.setattr(prezzi, "_PREZZI_CACHE", {})
    monkeypatch.setattr(notifications, "_PATH", tmp_path / "settings" / "notifications.json")
    monkeypatch.setattr("exporters.biglietti.lookups._PREZZO_LOOKUP_CACHE", None)
    monkeypatch.setattr(prezzi_cache, "save_prezzi_cache", lambda *a, **k: None)
    monkeypatch.setattr(prezzi_cache, "load_prezzi_cache", lambda: {})
    # Prevent the tab's after-idle restore from loading the developer's real
    # SQLite Listini snapshot while this fixture is exercising its temp file.
    monkeypatch.setattr(source_manager, "load", lambda _key: None)
    # These tests exercise the reference-map/override workflow.  A developer's
    # locally cached Articoli workbook must not silently supply a Marca and
    # turn the deliberately unknown C010999S fixture into an assigned row.
    monkeypatch.setattr(prezzi, "_load_articoli_marca_lookup", lambda: {})
    prezzi._load_reference_category_map.cache_clear()
    yield tmp_path
    prezzi._load_reference_category_map.cache_clear()


def _point_price_cache_at(monkeypatch, path):
    from utility import prezzi_cache

    monkeypatch.setattr(prezzi_cache, "load_prezzi_cache",
                        lambda: {"source_path": str(path), "source_file": path.name})


# ---------------------------------------------------------------- exporter price lookup

def test_price_lookup_follows_category_assignments_without_restart(category_env, listini, monkeypatch):
    _point_price_cache_at(monkeypatch, listini)

    before, _ = exporter.load_prezzo_lookup()
    assert ("__ARTICLE_CATEGORY__", "C010999S") not in before
    assert exporter._prezzo_match_for("C010999S", "00102", before)[:3] == ("", False, "")   # nothing to inherit yet

    prezzi.save_category_override("C010999S", "MED-Cottone")
    after, _ = exporter.load_prezzo_lookup()
    assert after[("__ARTICLE_CATEGORY__", "C010999S")] == "MED-Cottone"
    # colour 00102 was never priced for C010999S: it now takes MED-Cottone's price
    assert exporter._prezzo_match_for("C010999S", "00102", after)[:3] == (4.5, True, "MED-Cottone")

    prezzi.remove_category_override("C010999S")
    undone, _ = exporter.load_prezzo_lookup()
    assert ("__ARTICLE_CATEGORY__", "C010999S") not in undone


def test_price_lookup_is_still_cached_when_nothing_changed(category_env, listini, monkeypatch):
    _point_price_cache_at(monkeypatch, listini)

    first, _ = exporter.load_prezzo_lookup()
    second, _ = exporter.load_prezzo_lookup()

    assert first is second


def test_category_sources_fingerprint_changes_with_assignments(category_env):
    before = prezzi.category_sources_fingerprint()
    prezzi.save_category_override("C010999S", "MED-Cottone")
    assigned = prezzi.category_sources_fingerprint()
    prezzi.remove_category_override("C010999S")

    assert assigned != before
    assert prezzi.category_sources_fingerprint() != assigned


def test_category_merge_applies_to_reference_and_manual_assignments(category_env):
    prezzi.save_category_override("C010766S", "MED- MICROTENCEL RITORTO")
    reference_before = prezzi._REFERENCE_MAP_PATH.read_text(encoding="utf-8")

    prezzi.rename_category("MED- MICROTENCEL-UNICO", "MED-Microtencel")
    prezzi.rename_category("MED- MICROTENCEL RITORTO", "MED-Microtencel")

    assert prezzi.category_for_article("C010714S") == "MED-Microtencel"
    assert prezzi.category_for_article("C010766S") == "MED-Microtencel"
    assert "MED-Microtencel" in prezzi.known_categories()
    assert not any("microtencel" in name.casefold() and name != "MED-Microtencel"
                   for name in prezzi.known_categories())
    assert prezzi._REFERENCE_MAP_PATH.read_text(encoding="utf-8") == reference_before
    backups = list(prezzi._CATEGORY_ALIASES_PATH.parent.glob("prezzi_category_aliases_*.bak"))
    assert len(backups) == 2
    assert any(path.read_text(encoding="utf-8") == "{}" for path in backups)


def test_deleted_category_does_not_fall_back_to_its_old_price(category_env, monkeypatch):
    reference_map = category_env / "category-map.json"
    reference_map.write_text(
        '{"MED-Cottone": ["C010003S"], "MED-Lino": ["C010032S"]}',
        encoding="utf-8",
    )
    monkeypatch.setattr(prezzi, "_REFERENCE_MAP_PATH", reference_map)
    prezzi._load_reference_category_map.cache_clear()
    try:
        frame = pd.DataFrame([
            {"CLARTICOLO": "C010003S", "CLCOLORE": "00101", "LIVELLOLPZ": 1, "PREZZOLPZ": 4.0},
            {"CLARTICOLO": "C010032S", "CLCOLORE": "00101", "LIVELLOLPZ": 1, "PREZZOLPZ": 4.0},
        ])

        prezzi.delete_category("MED-Cottone")
        enriched = prezzi.enrich_categories(frame)
        removed = enriched.loc[enriched["CLARTICOLO"] == "C010003S"].iloc[0]
        lookup = prezzi.build_price_lookup(enriched)

        assert removed["CATEGORY"] == ""
        assert removed["_CATEGORY_REVIEW"]
        assert not any(key[0] == "__ARTICLE_CATEGORY__" and key[1] == "C010003S" for key in lookup)
        assert ("__CATEGORY__", "00101", "med-cottone") not in lookup
    finally:
        prezzi._load_reference_category_map.cache_clear()


def test_category_alias_fingerprint_changes_and_cycles_are_rejected(category_env):
    before = prezzi.category_sources_fingerprint()
    prezzi.rename_category("MED-Cottone", "MED-Cotton")
    assert prezzi.category_sources_fingerprint() != before
    with pytest.raises(ValueError):
        prezzi.rename_category("MED-Cotton", "MED-Cottone")


# ---------------------------------------------------------------- dropdown

def test_category_dropdown_lists_each_category_once(category_env):
    frame = prezzi.enrich_categories(pd.DataFrame(_listini_rows()))    # carries the display form "MED-Cottone"

    names = prezzi.known_categories(frame)

    assert len([n for n in names if n.casefold() == "med-cottone"]) == 1
    assert len({n.casefold() for n in names}) == len(names)
    prezzi.save_category_override("C010999S", "med-cottone")             # a different spelling of an existing one
    assert len([n for n in prezzi.known_categories(frame) if n.casefold() == "med-cottone"]) == 1


# ---------------------------------------------------------------- Prezzi tab

def _pump(root, condition, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        if condition():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display available")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture(autouse=True)
def _run_tab_threads_inline(monkeypatch):
    """Tk only accepts after() from a worker thread while mainloop() runs; these tests poll with
    update() instead, so the tab's background loads run inline (the callbacks still go through after())."""
    import types

    class InlineThread:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            self._target, self._args, self._kwargs = target, args, kwargs or {}

        def start(self):
            self._target(*self._args, **self._kwargs)

    try:
        from gui.tabs import prezzi_tab
    except Exception:  # noqa: BLE001 -- tkinter missing: the Tk tests skip themselves anyway
        return
    monkeypatch.setattr(prezzi_tab, "threading", types.SimpleNamespace(Thread=InlineThread))


def _open_keys(prefix="prezzi-"):
    from utility import notifications

    return {item["key"] for item in notifications.list_open() if item["key"].startswith(prefix)}


def _load(tab, root, path):
    tab._load_path(str(path), save_cache=False, force=True)
    assert _pump(root, lambda: not tab._uploading)


def test_loading_listini_closes_prezzi_notifications_that_no_longer_apply(category_env, listini, tk_root):
    from gui.tabs.prezzi_tab import PrezziTab
    from utility import notifications

    notifications.add("prezzi-old-problem:X", "Old", "was fixed in the new file", "Prezzi")
    notifications.add("situazione-other", "Other", "belongs to another page", "Situazione")
    tab = PrezziTab(tk_root, on_notifications=lambda issues: None)

    _load(tab, tk_root, listini)

    open_keys = _open_keys("")
    assert "prezzi-old-problem:X" not in open_keys          # not reported any more -> closed
    assert "situazione-other" in open_keys                  # other features are never touched


def test_assigning_a_category_closes_its_review_notification(category_env, listini, tk_root):
    from gui.tabs.prezzi_tab import PrezziTab
    from utility import notifications

    tab = PrezziTab(tk_root, on_notifications=lambda issues: [
        notifications.add(i["key"], i["title"], i["message"], "Prezzi") for i in issues])
    _load(tab, tk_root, listini)
    assert "prezzi-category-review:C010999S" in _open_keys()

    prezzi.save_category_override("C010999S", "MED-Cottone")
    done = []
    tab.reapply_categories(on_done=lambda: done.append(1))
    assert _pump(tk_root, lambda: done)

    assert "prezzi-category-review:C010999S" not in _open_keys()
    assert tab.prezzi_df.loc[tab.prezzi_df["CLARTICOLO"] == "C010999S", "CATEGORY"].eq("MED-Cottone").all()


def test_failed_validation_never_closes_notifications(category_env, listini, tk_root, monkeypatch):
    from gui.tabs.prezzi_tab import PrezziTab
    from utility import notifications

    notifications.add("prezzi-keep-me", "Keep", "must survive a failed check", "Prezzi")
    monkeypatch.setattr(prezzi, "validate_price_data", lambda df: (_ for _ in ()).throw(RuntimeError("boom")))
    tab = PrezziTab(tk_root, on_notifications=lambda issues: None)

    _load(tab, tk_root, listini)

    assert "prezzi-keep-me" in _open_keys()


def test_reapply_waits_for_a_running_load_instead_of_racing_it(category_env, tk_root, monkeypatch):
    from gui.tabs.prezzi_tab import PrezziTab

    tab = PrezziTab(tk_root)
    tab._loaded_source_path = "somewhere.xlsx"
    tab._uploading = True
    started = []
    monkeypatch.setattr(tab, "_load_path", lambda *a, **k: started.append((a, k)))

    tab.reapply_categories()
    _pump(tk_root, lambda: False, timeout=0.5)
    assert started == []                                    # a load is running: don't start a second one

    tab._uploading = False
    assert _pump(tk_root, lambda: started)
    assert started[0][1]["force"] is True


def test_reapply_reports_back_even_when_the_listini_file_is_gone(category_env, listini, tk_root):
    from gui.tabs.prezzi_tab import PrezziTab

    tab = PrezziTab(tk_root)
    _load(tab, tk_root, listini)
    listini.unlink()                                        # moved/deleted since it was loaded
    done = []

    tab.reapply_categories(on_done=lambda: done.append(1))

    assert _pump(tk_root, lambda: done)                     # the Category Review screen is never left waiting
    assert not tab._uploading


def _two_categories_listini(second_price=4.0):
    """MED-Cottone (C010003S) and MED-Lino (C010032S) price colour 00101 the same or differently."""
    return pd.DataFrame([
        {"CLARTICOLO": "C010003S", "CLCOLORE": "00101", "LIVELLOLPZ": 1, "PREZZOLPZ": 4.0, "CATEGORY": "MED-Cottone"},
        {"CLARTICOLO": "C010003S", "CLCOLORE": "00102", "LIVELLOLPZ": 1, "PREZZOLPZ": 5.0, "CATEGORY": "MED-Cottone"},
        {"CLARTICOLO": "C010032S", "CLCOLORE": "00101", "LIVELLOLPZ": 1, "PREZZOLPZ": second_price, "CATEGORY": "MED-Lino"},
        {"CLARTICOLO": "C010032S", "CLCOLORE": "00999", "LIVELLOLPZ": 1, "PREZZOLPZ": 7.0, "CATEGORY": "MED-Lino"},   # only Lino has it
    ])


def test_a_merge_of_categories_with_the_same_prices_has_no_warning(category_env):
    assert prezzi.category_merge_conflicts("MED-Lino", "MED-Cottone", _two_categories_listini(4.0)) == []


def test_a_merge_of_categories_that_price_a_colour_differently_names_the_colour(category_env):
    conflicts = prezzi.category_merge_conflicts("MED-Lino", "MED-Cottone", _two_categories_listini(4.8))
    assert len(conflicts) == 1 and "colour 101" in conflicts[0] and "4.8 in MED-Lino" in conflicts[0] and "4 in MED-Cottone" in conflicts[0]
    assert "102" not in conflicts[0] and "999" not in conflicts[0]               # a colour only one of them prices is safe
    assert prezzi.category_merge_conflicts("MED-Lino", "MED-Cottone", None) == []


def test_the_merge_check_uses_the_current_price_and_the_names_as_they_are_now(category_env):
    frame = _two_categories_listini(4.0)
    old = frame.iloc[[2]].copy()
    old["PREZZOLPZ"] = 9.9                                                   # a superseded price (rows are oldest-first)
    frame = pd.concat([old, frame], ignore_index=True)
    assert prezzi.category_merge_conflicts("MED-Lino", "MED-Cottone", frame) == []
    prezzi.rename_category("MED-Lino", "MED-Linen")
    assert prezzi.category_merge_conflicts("MED-Linen", "MED-Cottone", _two_categories_listini(4.8))


def test_a_rename_merge_or_removal_can_be_listed_and_undone(category_env):
    prezzi.rename_category("MED- MICROTENCEL-UNICO", "MED-Microtencel")
    prezzi.rename_category("MED- MICROTENCEL RITORTO", "MED-Microtencel")
    prezzi.delete_category("MED-Cottone")
    changes = dict(prezzi.list_category_changes())
    assert changes == {"MED- Microtencel-Unico": "MED-Microtencel", "MED- Microtencel Ritorto": "MED-Microtencel",
                       "MED-Cottone": ""}                                        # listed as spelled, not as stored
    assert prezzi.category_for_article("C010714S") == "MED-Microtencel"
    # undo the merge of one of them: its articles are back in their own category, the other stays merged
    prezzi.restore_category("med- microtencel-unico")
    assert prezzi.category_for_article("C010714S").casefold().endswith("unico")
    assert prezzi.category_for_article("C010766S") == "MED-Microtencel"
    # undo the removal: the articles have their category (and its price) again
    assert prezzi.category_for_article("C010003S") == ""
    prezzi.restore_category("MED-Cottone")
    assert prezzi.category_for_article("C010003S") == "MED-Cottone"
    with pytest.raises(ValueError):
        prezzi.restore_category("MED-Cottone")                                # nothing left to undo


def test_only_the_newest_backups_of_the_changes_are_kept(category_env, monkeypatch):
    monkeypatch.setattr(prezzi, "MAX_CATEGORY_BACKUPS", 3)
    for index in range(6):
        prezzi.rename_category(f"MED-Old{index}", f"MED-New{index}")
    assert len(list(prezzi._CATEGORY_ALIASES_PATH.parent.glob("prezzi_category_aliases_*.bak"))) == 3
    assert len(prezzi.list_category_changes()) == 6                          # pruning never touches the changes themselves
