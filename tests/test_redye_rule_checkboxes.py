"""The re-dye rules of the Data Analysis Production page can be switched off one by one."""
import types

import pandas as pd
import pytest

from calculate.analysis import insights
from calculate.analysis.settings import make


def _runs():
    rows = [("D1", "C1", 0), ("L1", "C2", 0), ("D2", "C3RI", 0), ("D3", "C4", 1), ("L2", "C5", 1)]
    frame = pd.DataFrame({"ordine": [r[0] for r in rows], "codice": [r[1] for r in rows],
                          "rework": [r[2] for r in rows]})
    for column, value in (("machine", "M1"), ("kg", 100.0), ("start", pd.Timestamp("2026-11-01")), ("theo", 60.0),
                          ("act", 60.0), ("rebuilt", False), ("alarms", 0), ("manual", 0), ("water", 10.0),
                          ("process", ""), ("cliente", "ACME-1"), ("unusable", False), ("repaired", False)):
        frame[column] = value
    return frame[list(insights.RUN_COLUMNS)]


@pytest.mark.parametrize("off, share, kg", [
    ((), 0.8, 100.0),
    (("rework",), 0.6, 200.0),                      # D3 becomes production, L2 is still a re-dye by its L
    (("order_l",), 0.6, 200.0),
    (("codice:RI",), 0.6, 200.0),
    (("order_l", "codice:RI", "codice:AR", "codice:AY", "process", "rework"), 0.0, 500.0),
])
def test_switched_off_rules_do_not_make_a_run_a_redye(off, share, kg):
    result = insights.insights_from_runs(_runs(), make(redye_disabled_rules=off))

    assert result.plant["redye_share"] == pytest.approx(share)
    assert result.plant["kg"] == kg
    assert {key for key, *_rest, enabled in result.redye_rules if not enabled} == set(off)


def test_unticking_a_box_updates_the_page_and_the_export_data():
    tk = pytest.importorskip("tkinter")
    from gui.tabs.data_analysis_tab import DataAnalysisTab

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        root.withdraw()
        tab = DataAnalysisTab(root)
        tab.report = types.SimpleNamespace(insights=insights.insights_from_runs(_runs(), make()), insights_origin="")
        tab._fill_production(tab.report.insights)
        assert all(variable.get() for variable in tab._redye_vars.values()) and len(tab._redye_vars) == 6

        tab._redye_vars["rework"].set(False)
        tab._on_redye_rules_changed()

        assert tab.report.insights.plant["redye_share"] == pytest.approx(0.6)
        assert tab.month_tree.item(tab.month_tree.get_children()[0], "values")[3] == "60.0%"
        assert not tab._redye_vars["rework"].get()
    finally:
        root.destroy()
