"""The Weekly Machine Plan Excel holds both tables of the page: the plan and the 'Machine totals' above it."""
import tkinter as tk
from types import SimpleNamespace

import openpyxl
import pandas as pd
import pytest

from gui.tabs import weekly_machine_plan_tab as wm


def _weights():
    return pd.DataFrame([
        {"week_of_year": 51, "machine_name": "M/C 5", "cliente": "MED", "bagno": "T1", "peso": 100.456},
        {"week_of_year": 51, "machine_name": "M/C 5", "cliente": "MED", "bagno": "T2", "peso": 50.1},
        {"week_of_year": 52, "machine_name": "M/C 8", "cliente": "ELVY", "bagno": "T3", "peso": 75.0},
    ])


def test_the_excel_has_the_plan_and_the_machine_totals_exactly_as_the_page_shows_them(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        tab = wm.WeeklyMachinePlanTab(root, SimpleNamespace(batch_weights=_weights()))
        tab.refresh()
        target = tmp_path / "plan.xlsx"
        monkeypatch.setattr(wm.filedialog, "asksaveasfilename", lambda **k: str(target))
        monkeypatch.setattr(wm.messagebox, "showinfo", lambda *a, **k: None)
        tab.export()
        book = openpyxl.load_workbook(target)
        assert book.sheetnames == ["Machine Plan", "Machine totals"]
        shown = [tab.summary_tree.item(i)["values"] for i in tab.summary_tree.get_children()]
        exported = [[c.value for c in row] for row in book["Machine totals"].iter_rows(min_row=2)]
        assert [[a, b, float(c), int(d)] for a, b, c, d in shown] == [[a, b, float(c), d] for a, b, c, d in exported]
        assert exported[0] == ["M/C 5", "MED", 150.56, 2]                   # rounded to 2 decimals like the page
        assert [c.value for c in book["Machine totals"][1]] == [tab.summary_tree.heading(c)["text"] for c in tab.summary_tree["columns"]]
        assert [c.value for c in book["Machine Plan"][1]] == [tab.tree.heading(c)["text"] for c in tab.tree["columns"]]
        assert len(list(book["Machine Plan"].iter_rows(min_row=2))) == len(tab.tree.get_children())
    finally:
        root.destroy()
