"""The Price Changes Excel shows what the window shows: its 9 columns only, prices to 2 decimals, the change to 1 decimal with a sign."""
import openpyxl
import pandas as pd

from gui.tabs.prezzi_tab import PrezziTab

COLUMNS = ("CLARTICOLO", "CLCOLORE", "CLDESCR", "CATEGORY", "old_price", "new_price", "pct_change", "changed_on", "issue")
LABELS = {"CLARTICOLO": "Articolo", "CLCOLORE": "Colore", "CLDESCR": "Descr. Colore", "CATEGORY": "Category",
          "old_price": "Old Price", "new_price": "New Price", "pct_change": "Change %", "changed_on": "Changed On", "issue": "Issue"}


def _anomalies():
    return pd.DataFrame([
        {"CLARTICOLO": "C010877S", "CLCOLORE": "598", "CLDESCR": "BLENDA", "CATEGORY": "MED-Cottone", "old_price": 5.123456,
         "new_price": 6.987654, "pct_change": 36.4012, "changed_on": "2026-11-02", "issue": "Price up", "internal_id": 9},
        {"CLARTICOLO": "C130027S", "CLCOLORE": "304", "CLDESCR": "BLU", "CATEGORY": "ELVY", "old_price": 8.0,
         "new_price": 6.5, "pct_change": -18.75, "changed_on": "2026-11-05", "issue": "Price down", "internal_id": 10},
    ])


def test_the_export_has_the_windows_columns_and_the_windows_rounding(tmp_path):
    frame = PrezziTab._price_changes_export_frame(_anomalies(), COLUMNS, LABELS)
    assert list(frame.columns) == [LABELS[c] for c in COLUMNS]                       # internal_id is not shown, so not exported
    target = tmp_path / "pc.xlsx"
    PrezziTab._write_price_changes(str(target), frame)
    sheet = openpyxl.load_workbook(target)["Price Changes"]
    rows = [[c.value for c in row] for row in sheet.iter_rows(min_row=2)]
    assert rows[0][4:7] == [5.12, 6.99, 36.4] and rows[1][4:7] == [8.0, 6.5, -18.8]    # as the window prints them (.2f / .2f / +.1f)
    assert [sheet.cell(2, c).number_format for c in (5, 6, 7)] == ["0.00", "0.00", '+0.0"%";-0.0"%";0.0"%"']
    assert rows[0][0] == "C010877S" and rows[0][7] == "2026-11-02" and rows[1][8] == "Price down"
