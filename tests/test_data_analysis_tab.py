"""Data Analysis page: shows a report, filters it, opens the page of a finding, exports, survives a failing run."""
import time
import types
from datetime import datetime
from tkinter import ttk

import openpyxl
import pytest

from calculate.analysis.findings import AnalysisReport, Finding, Severity
from gui.gui import ConverterApp
from gui.tabs import data_analysis_tab as module
from gui.tabs.data_analysis_tab import DataAnalysisTab
from tests.tk_helpers import create_tk_root

KEEP = []


class InlineThread:
    """Tk only accepts after() from another thread while mainloop() runs, which a test does not have:
    the worker runs on the calling thread (its hand-back to the UI still goes through after())."""

    def __init__(self, target=None, args=(), kwargs=None, name=None, daemon=None):
        self._target, self._args, self._kwargs = target, args, kwargs or {}

    def start(self):
        self._target(*self._args, **self._kwargs)


@pytest.fixture(autouse=True)
def _run_the_worker_inline(monkeypatch):
    monkeypatch.setattr(module, "threading", types.SimpleNamespace(Thread=InlineThread))


def finding(check, severity, title, page="", count=3, examples=("row 5: x",)):
    return Finding(check=check, area="Source files", severity=severity, title=title, detail="why it matters",
                   action="what to do", source="dfm", count=count, examples=examples, page=page)


def report(*findings, failures=(), unreadable=None):
    now = datetime(2026, 12, 8, 10, 0)
    return AnalysisReport(findings=list(findings), checks_run=["a", "b", "c"], failures=list(failures),
                          unreadable=dict(unreadable or {}), started_at=now, finished_at=now)


@pytest.fixture()
def root():
    window = create_tk_root()
    KEEP.append(window)
    yield window
    window.update()


def state_of(button) -> str:
    """The app's ttk.Button is gui.modern_widgets.RoundedButton (a Canvas): its enabled/disabled state is ``_state``."""
    return button._state


def pump(widget, until, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end and not until():
        widget.update()
        time.sleep(0.01)
    return until()


def make_tab(root, result, open_page=None, **kw):
    tab = DataAnalysisTab(root, open_page=open_page, runner=lambda progress=None: result, **kw)
    tab.pack(fill="both", expand=True)
    root.update()
    return tab


SAMPLE = (
    finding("a.high", Severity.HIGH, "A high problem", page="Prezzi"),
    finding("b.medium", Severity.MEDIUM, "A medium problem"),
    finding("c.low", Severity.LOW, "A low problem"),
    finding("d.info", Severity.INFO, "Header repeated", count=1),
)


def titles(tab):
    return [tab.tree.set(i, "finding") for i in tab.tree.get_children()]


def test_it_shows_a_hint_until_the_first_run(root):
    tab = make_tab(root, report(*SAMPLE))
    assert tab.tree.get_children() == () and "Run analysis" in tab.status_var.get()
    assert state_of(tab.export_button) == "disabled" and state_of(tab.goto_button) == "disabled"   # nothing to export yet


def test_a_run_fills_the_list_most_severe_first_and_hides_info_by_default(root):
    tab = make_tab(root, report(*SAMPLE))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    assert titles(tab) == ["A high problem", "A medium problem"]            # default filter: Medium and above
    assert "High: 1" in tab.counts_var.get() and "Info: 1" in tab.counts_var.get()
    assert state_of(tab.run_button) == "normal" and state_of(tab.export_button) == "normal"
    tab.severity_filter.set("All")
    root.update()
    assert titles(tab) == ["A high problem", "A medium problem", "A low problem", "Header repeated"]
    tab.severity_filter.set("High")
    root.update()
    assert titles(tab) == ["A high problem"]


def test_search_looks_in_the_title_and_the_evidence(root):
    tab = make_tab(root, report(finding("x.one", Severity.HIGH, "First", examples=("Partita 777",)),
                               finding("x.two", Severity.HIGH, "Second")))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    tab.search_var.set("777")
    root.update()
    assert titles(tab) == ["First"]
    tab.search_var.set("nothing like this")
    root.update()
    assert titles(tab) == [] and "Nothing to show" in tab.detail.get("1.0", "end")


def test_selecting_a_finding_shows_what_it_means_the_evidence_and_the_action(root):
    tab = make_tab(root, report(finding("a.high", Severity.HIGH, "A high problem", count=40, examples=("row 5: x", "row 9: y"))))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    text = tab.detail.get("1.0", "end")
    assert "A high problem" in text and "why it matters" in text and "what to do" in text
    assert "first 2 of 40" in text and "row 9: y" in text


def test_go_to_page_calls_back_with_the_page_of_the_finding(root):
    opened = []
    tab = make_tab(root, report(SAMPLE[0], SAMPLE[1]), open_page=lambda name: opened.append(name) or True)
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    assert state_of(tab.goto_button) == "normal"                    # the high finding names the Prezzi page
    tab.goto_button._on_click()
    assert opened == ["Prezzi"]
    tab.tree.selection_set(tab.tree.get_children()[1])                      # the medium one names no page
    root.update()
    assert state_of(tab.goto_button) == "disabled"


def test_a_run_that_raises_leaves_the_page_usable(root, caplog):
    def runner(progress=None):
        raise RuntimeError("disk gone")

    tab = DataAnalysisTab(root, runner=runner)
    tab.pack()
    with caplog.at_level("ERROR"):
        tab.start()
        assert pump(root, lambda: "stopped" in tab.status_var.get())
    assert "disk gone" in tab.status_var.get() and state_of(tab.run_button) == "normal"
    assert tab._running is False
    tab.start()                                                              # it can be run again
    assert pump(root, lambda: tab._running is False and "stopped" in tab.status_var.get())


def test_a_second_press_while_running_does_not_start_a_second_run(root):
    calls = []
    tab = DataAnalysisTab(root, runner=lambda progress=None: calls.append(1) or report(SAMPLE[0]))
    tab.pack()
    tab._running = True                       # a run is in progress
    tab.start()
    assert calls == []
    tab._running = False
    tab.start()
    assert pump(root, lambda: tab.report is not None) and calls == [1]


def test_skipped_parts_of_the_run_are_stated_in_the_status(root):
    tab = make_tab(root, report(SAMPLE[0], failures=[("x.check", "boom")], unreadable={"dfm": "broken"}))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    assert "2 could not run" in tab.status_var.get()


def test_export_writes_every_finding_to_excel(root, tmp_path, monkeypatch):
    tab = make_tab(root, report(*SAMPLE))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    target = tmp_path / "out.xlsx"
    monkeypatch.setattr(module.filedialog, "asksaveasfilename", lambda **k: str(target))
    shown = []
    monkeypatch.setattr(module.messagebox, "showinfo", lambda *a, **k: shown.append(a))
    tab.export()
    sheet = openpyxl.load_workbook(target)["Findings"]
    rows = list(sheet.iter_rows(values_only=True))
    assert [r[0] for r in rows[1:]] == ["High", "Medium", "Low", "Info"]       # the export ignores the on-screen filter
    assert rows[0][4] == "Finding" and shown


def test_export_failure_is_shown_not_raised(root, tmp_path, monkeypatch):
    tab = make_tab(root, report(*SAMPLE))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    monkeypatch.setattr(module.filedialog, "asksaveasfilename", lambda **k: str(tmp_path / "missing" / "x.xlsx"))
    monkeypatch.setattr(module.DataAnalysisTab, "_write_workbook", staticmethod(lambda path, rep: (_ for _ in ()).throw(OSError("locked"))))
    errors = []
    monkeypatch.setattr(module.messagebox, "showerror", lambda *a, **k: errors.append(a))
    tab.export()
    assert errors and "locked" in errors[0][1]


# --------------------------------------------------------------------- the app's own page navigation
def test_open_page_by_name_selects_nested_pages_and_reports_a_missing_one(root):
    outer = ttk.Notebook(root)
    outer.pack()
    plain = ttk.Frame(outer)
    group = ttk.Frame(outer)
    outer.add(plain, text="Prezzi")
    outer.add(group, text="Ordine")
    inner = ttk.Notebook(group)
    inner.pack()
    inner.add(ttk.Frame(inner), text="Ordine Elvy")
    inner.add(ttk.Frame(inner), text="Ordine Med")
    root.update()
    find = ConverterApp._open_page_by_name
    assert find(root, "ordine med") is True
    assert outer.select() == str(group) and inner.index(inner.select()) == 1
    assert find(root, " Prezzi ") is True and outer.select() == str(plain)
    assert find(root, "No such page") is False


# --------------------------------------------------------------------- production page
def sample_insights():
    import pandas as pd
    from calculate.analysis.insights import ProductionInsights
    machines = pd.DataFrame({
        "runs": [300, 12], "kg": [210000.0, 90.0], "avg_kg": [700.0, 7.5], "runs_with_times": [250, 0],
        "median_over_min": [-282.0, float("nan")], "median_theo_min": [879.0, float("nan")], "alarms_per_run": [14.1, 2.0],
        "manual_per_run": [5.6, 1.0], "redye_share": [0.04, 0.0], "over_pct": [-32.1, float("nan")], "water_per_kg": [75.7, 80.0]},
        index=["MC04", "MC11"])
    months = pd.DataFrame({"runs": [260, 79], "kg": [1.0e5, 3.0e4], "redye_share": [0.07, 0.038], "alarms_per_run": [17.0, 18.6],
                           "median_over_min": [-40.0, float("nan")]}, index=["2026-09", "2026-10"])
    customers = pd.DataFrame({"runs": [138], "kg": [16276.0], "redye_share": [0.27]}, index=["EL KAMAL"])
    customer_monthly = pd.DataFrame(
        {"runs": [138], "kg": [16276.0], "redye_share": [0.27]},
        index=pd.MultiIndex.from_tuples([("2026-09", "EL KAMAL")], names=["month", "customer"]),
    )
    machine_monthly = pd.DataFrame(
        {"runs": [300, 12], "kg": [210000.0, 90.0], "redye_share": [0.04, 0.0],
         "median_over_min": [-282.0, float("nan")], "median_theo_min": [879.0, float("nan")],
         "over_pct": [-32.1, float("nan")]},
        index=pd.MultiIndex.from_tuples([("2026-09", "MC04"), ("2026-09", "MC11")],
                                         names=["month", "machine"]),
    )
    return ProductionInsights(first_start=pd.Timestamp("2025-02-02"), last_start=pd.Timestamp("2026-10-06"), runs_total=6475,
                              runs_used=6475, runs_excluded=0, runs_repaired=799, runs_with_times=6473, runs_time_rebuilt=1122, runs_blind_bath=2,
                              redye_signals={"Ordine starts with L": 54, "Codice ends in RI/AR/AY": 330}, machines=machines, months=months,
                              customers=customers, customers_all=customers, customer_monthly=customer_monthly,
                              machine_monthly=machine_monthly)


def rows_of(tree):
    return [tree.item(i, "values") for i in tree.get_children()]


def test_the_production_page_shows_machines_months_and_customers(root):
    result = report(SAMPLE[0])
    result.insights = sample_insights()
    tab = make_tab(root, result)
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    machines = rows_of(tab.machine_tree)
    assert machines == [("MC04", "300", "210,000", "-282", "-32%", "4.0%"),
                        ("MC11", "12", "90", "", "", "0.0%")]
    assert rows_of(tab.month_tree)[1][:2] == ("2026-10", "79")
    assert rows_of(tab.customer_tree) == [("EL KAMAL", "138", "16,276", "27.0%")]
    note = tab.production_note.get()
    assert "6,475 runs from 02/02/2025 to 06/10/2026" in note and "799 rows with misplaced cells were realigned first" in note
    assert "1,122 empty Actual times were rebuilt" in note and "Ordine starts with L (54)" in note and "2 blind baths (T.C)" in note
    assert "left out" not in note and "months the machines logged" not in note


def test_selecting_a_month_hides_zero_production_customers_but_keeps_machine_zeroes(root):
    result = report(SAMPLE[0])
    result.insights = sample_insights()
    tab = make_tab(root, result)
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    october = next(item for item in tab.month_tree.get_children()
                   if tab.month_tree.set(item, "month") == "2026-10")
    tab.month_tree.selection_set(october)
    tab.month_tree.event_generate("<<TreeviewSelect>>")
    root.update()
    assert rows_of(tab.customer_tree) == []
    assert rows_of(tab.machine_tree) == [("MC04", "0", "0", "", "", "0.0%"),
                                          ("MC11", "0", "0", "", "", "0.0%")]


def test_production_treeview_heading_sorts_numbers_and_dates(root):
    tab = make_tab(root, report(SAMPLE[0]))
    tab._fill_production(sample_insights())
    tab.month_tree._production_sort_methods["runs"]("runs")
    assert [tab.month_tree.set(item, "runs") for item in tab.month_tree.get_children()] == ["79", "260"]
    tab.month_tree._production_sort_methods["runs"]("runs")
    assert [tab.month_tree.set(item, "runs") for item in tab.month_tree.get_children()] == ["260", "79"]


def test_the_production_page_says_so_when_there_are_no_figures(root):
    tab = make_tab(root, report(SAMPLE[0]))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    assert rows_of(tab.machine_tree) == [] and "No production figures" in tab.production_note.get()
    assert "stored when it was uploaded" in tab.production_note.get() and "another computer" in tab.production_note.get()


def test_a_new_run_replaces_the_previous_production_figures(root):
    first, second = report(SAMPLE[0]), report(SAMPLE[0])
    first.insights = sample_insights()
    results = iter([first, second])
    tab = DataAnalysisTab(root, runner=lambda progress=None: next(results))
    tab.pack()
    for _ in range(2):
        tab.report = None
        tab.start()
        assert pump(root, lambda: tab.report is not None)
    assert rows_of(tab.machine_tree) == []


def test_export_adds_machine_month_and_customer_sheets(root, tmp_path, monkeypatch):
    result = report(*SAMPLE)
    result.insights = sample_insights()
    tab = make_tab(root, result)
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    target = tmp_path / "out.xlsx"
    monkeypatch.setattr(module.filedialog, "asksaveasfilename", lambda **k: str(target))
    monkeypatch.setattr(module.messagebox, "showinfo", lambda *a, **k: None)
    tab.export()
    book = openpyxl.load_workbook(target)
    assert book.sheetnames == ["Findings", "Machines", "Months", "Customers"]
    machines = list(book["Machines"].iter_rows(values_only=True))
    assert machines[0][0] == "Machine" and machines[1][0] == "MC04" and machines[1][1] == 300
    assert machines[2][machines[0].index("median_over_min")] is None                 # NaN is an empty cell
    assert book["Findings"].auto_filter.ref == book["Findings"].dimensions
    assert book["Findings"].freeze_panes == "A2"
    assert book["Months"].sheet_view.showGridLines is False
    assert book["Months"].auto_filter.ref == book["Months"].dimensions
    assert book["Months"]["A1"].fill.fgColor.rgb.endswith("16324F")
    assert book["Months"]["A2"].fill.fgColor.rgb.endswith("F1F5F9")


def test_a_value_that_rounds_to_zero_is_shown_as_zero_not_minus_zero():
    assert DataAnalysisTab._num(-0.4, "+.0f") == "0" and DataAnalysisTab._num(-2.6, "+.0f") == "-3"
    assert DataAnalysisTab._num(float("nan"), ".0f") == "" and DataAnalysisTab._num(None, ".0f") == ""


# --------------------------------------------------------------------- extract this problem to Excel
def finding_with_items(count=12):
    items = [{"Excel row": 10 + i, "Detail": f"problem {i}"} for i in range(count)]
    return Finding(check="listini.duplicate_rows", area="Source files", severity=Severity.MEDIUM, source="listini",
                   title="LISTINI.xlsx: 12 duplicate rows", detail="why", action="Delete the repeated rows", count=count,
                   examples=tuple(f"row {10 + i}: problem {i}" for i in range(5)), items=tuple(items))


def test_the_extract_button_follows_the_selection(root):
    tab = make_tab(root, report(finding_with_items()))
    assert state_of(tab.extract_button) == "disabled"
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    assert state_of(tab.extract_button) == "normal"
    tab.search_var.set("no such text")
    root.update()
    assert state_of(tab.extract_button) == "disabled"


def test_the_extract_writes_every_row_of_the_selected_problem_with_the_fix(root, tmp_path, monkeypatch):
    tab = make_tab(root, report(finding_with_items(12), SAMPLE[1]))
    tab.severity_filter.set("All")
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    root.update()
    tab.tree.selection_set(next(i for i in tab.tree.get_children() if tab.tree.set(i, "finding").startswith("LISTINI.xlsx")))
    root.update()
    target = tmp_path / "extract.xlsx"
    asked, shown = {}, []
    monkeypatch.setattr(module.filedialog, "asksaveasfilename", lambda **k: asked.update(k) or str(target))
    monkeypatch.setattr(module.messagebox, "showinfo", lambda *a, **k: shown.append(a))
    tab.extract_button._on_click()
    rows = list(openpyxl.load_workbook(target)["Items"].iter_rows(values_only=True))
    assert len(rows) == 13 and rows[0] == ("Excel row", "Detail", "Suggested fix") and rows[-1][0] == 21
    assert {r[2] for r in rows[1:]} == {"Delete the repeated rows"} and "12 rows" in shown[0][1]
    assert asked["initialfile"].startswith("listini_duplicate_rows_") and asked["initialfile"].endswith(".xlsx")
    extract = openpyxl.load_workbook(target)
    assert extract["Items"].sheet_view.showGridLines is False
    assert extract["Items"].auto_filter.ref == extract["Items"].dimensions
    assert extract["Items"]["A2"].fill.fgColor.rgb.endswith("F1F5F9")


def test_a_cancelled_extract_writes_nothing_and_a_failed_one_is_shown(root, tmp_path, monkeypatch):
    tab = make_tab(root, report(finding_with_items()))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    monkeypatch.setattr(module.filedialog, "asksaveasfilename", lambda **k: "")
    tab.extract_selected()
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setattr(module.filedialog, "asksaveasfilename", lambda **k: str(tmp_path / "x.xlsx"))
    monkeypatch.setattr(module, "write_finding_workbook", lambda *a, **k: (_ for _ in ()).throw(OSError("file is open in Excel")))
    errors = []
    monkeypatch.setattr(module.messagebox, "showerror", lambda *a, **k: errors.append(a))
    tab.extract_selected()
    assert errors and "open in Excel" in errors[0][1]


def test_the_evidence_heading_points_to_the_extract_when_there_is_more_than_the_page_shows(root):
    tab = make_tab(root, report(finding_with_items(12)))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    assert "first 5 of 12" in tab.detail.get("1.0", "end") and "Extract this problem to Excel" in tab.detail.get("1.0", "end")
