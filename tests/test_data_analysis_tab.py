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
        "manual_per_run": [5.6, 1.0], "redye_share": [0.04, 0.0], "over_pct": [-32.1, float("nan")],
        "water_per_kg": [75.7, float("nan")], "consume_acqua": [15000.0, 900.0]},
        index=["MC04", "MC11"])
    months = pd.DataFrame({"runs": [260, 79], "kg": [1.0e5, 3.0e4], "redye_share": [0.07, 0.038],
                           "water_per_kg": [76.0, 78.0], "consume_acqua": [8000000.0, 4000000.0]},
                          index=["2026-09", "2026-10"])
    customers = pd.DataFrame({"runs": [452, 3419], "kg": [60845.0, 368079.0], "redye_share": [0.095, 0.061],
                              "water_per_kg": [75.0, 77.0], "consume_acqua": [3500000.0, 8500000.0]},
                             index=["EL KAMAL", "MED"])
    machine_columns = ["runs", "kg", "avg_kg", "runs_with_times", "median_over_min", "median_theo_min", "alarms_per_run",
                       "manual_per_run", "redye_share", "over_pct", "water_per_kg", "water_excluded", "consume_acqua"]
    machines_by_month = pd.DataFrame(
        [[200, 140000.0, 700.0, 150, -280.0, 879.0, 14.0, 5.0, 0.03, -32.0, 75.0, 0, 10000000.0],
         [100, 73597.0, 735.0, 80, -285.0, 880.0, 14.2, 5.1, 0.02, -32.0, 76.0, 0, 5000000.0],
         [12, 90.0, 7.5, 0, float("nan"), float("nan"), 2.0, 1.0, 0.0, float("nan"), 80.0, 0, 900.0]],
        index=pd.MultiIndex.from_tuples([("2026-09", "MC04"), ("2026-10", "MC04"), ("2026-09", "MC11")], names=["month", "machine"]),
        columns=machine_columns)
    customers_by_month = pd.DataFrame(
        {"runs": [30, 200, 150], "kg": [3000.0, 20000.0, 15000.0], "redye_share": [0.30, 0.05, 0.04],
         "water_per_kg": [80.0, 75.0, 77.0], "consume_acqua": [300000.0, 2000000.0, 6000000.0]},
        index=pd.MultiIndex.from_tuples([("2026-09", "EL KAMAL"), ("2026-09", "MED"), ("2026-10", "MED")], names=["month", "customer"]))
    return ProductionInsights(first_start=pd.Timestamp("2025-02-02"), last_start=pd.Timestamp("2026-10-06"), runs_total=6475,
                              runs_used=6475, runs_excluded=0, runs_repaired=799, runs_with_times=6473, runs_time_rebuilt=1122, runs_blind_bath=2, water_rows_excluded=85,
                              redye_signals={"Ordine starts with L": 54, "Codice ends in RI/AR/AY": 330},
                              plant={"redye_share": 0.06, "water_per_kg": 76.0, "consume_acqua": 12000000.0},
                              machines=machines, months=months,
                              customers=customers, machines_by_month=machines_by_month, customers_by_month=customers_by_month,
                              customer_monthly=customers_by_month)


def rows_of(tree):
    return [tree.item(i, "values") for i in tree.get_children()]


def test_the_production_page_shows_machines_months_and_customers(root):
    result = report(SAMPLE[0])
    result.insights = sample_insights()
    tab = make_tab(root, result)
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    machines = rows_of(tab.machine_tree)
    assert machines[0] == ("MC04", "300", "210,000", "4.0%", "76", "15,000")
    assert machines[1] == ("MC11", "12", "90", "0.0%", "", "900")
    assert list(tab.machine_tree["columns"]) == ["machine", "runs", "kg", "redye", "water", "consume_acqua"]
    assert list(tab.month_tree["columns"]) == ["month", "runs", "kg", "redye", "water", "consume_acqua"]
    assert list(tab.customer_tree["columns"]) == ["customer", "runs", "kg", "redye", "water", "consume_acqua"]
    assert rows_of(tab.month_tree)[0][0] == "All months" and rows_of(tab.month_tree)[2][:2] == ("2026-10", "79")
    assert rows_of(tab.month_tree)[0][-1] == "12,000,000" and rows_of(tab.month_tree)[1][-1] == "8,000,000"
    assert rows_of(tab.customer_tree)[0] == ("EL KAMAL", "452", "60,845", "9.5%", "75", "3,500,000")
    note = tab.production_note.get()
    assert "6,475 runs from 02/02/2025 to 06/10/2026" in note and "799 rows with misplaced cells were realigned first" in note
    assert "1,122 empty Actual times were rebuilt" in note and "Ordine starts with L (54)" in note and "2 blind baths (T.C)" in note
    assert "85 runs have no valid weight or water consumption and are left out of Water / kg" in note
    assert "months the machines logged" not in note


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
    assert book.sheetnames == ["Findings", "Months", "Machines", "Customers", "Machines by month", "Customers by month"]
    machines = list(book["Machines"].iter_rows(values_only=True))
    assert machines[0] == ("Machine", "Runs", "Kg", "Re-dye", "Water/kg", "Consume acqua")       # the page's columns, nothing else
    assert machines[1] == ("MC04", 300, 210000.0, 0.04, 75.7, 15000.0)
    assert machines[2][4] is None                                                                  # NaN is an empty cell, as on the page
    machine_sheet = book["Machines"]
    assert type(machine_sheet.cell(2, 2).value) is int
    redye_cell = machine_sheet.cell(2, 4)
    assert redye_cell.value == pytest.approx(0.04) and redye_cell.number_format == "0.0%"
    assert machine_sheet.cell(2, 3).number_format == "#,##0" and machine_sheet.cell(2, 5).number_format == "0"
    monthly = list(book["Machines by month"].iter_rows(values_only=True))
    assert monthly[0] == ("Month", "Machine", "Runs", "Kg", "Re-dye", "Water/kg", "Consume acqua")
    assert monthly[1][:3] == ("2026-09", "MC04", 200)
    assert monthly[-1][:2] == ("2026-10", "MC11") and monthly[-1][2:] == (0, 0, 0, 0, 0)        # no run that month: zeros, like the page
    assert list(book["Customers by month"].iter_rows(values_only=True))[1][:2] == ("2026-09", "EL KAMAL")
    for removed in ("avg_kg", "runs_with_times", "median_over_min", "median_theo_min", "alarms_per_run", "manual_per_run",
                    "over_pct", "water_excluded", "Manual/run", "Alarms/run"):
        assert not any(removed in str(cell.value) for sheet in book.worksheets[1:] for cell in sheet[1])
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


def test_extract_preserves_numeric_types_and_percentage_values(tmp_path):
    finding = Finding(
        check="decision.example", area="Production", severity=Severity.MEDIUM,
        title="Example percentages", detail="Details", action="Review",
        items=({"Runs": 3, "vs theoretical (%)": -32, "redye_share": 0.095, "Displayed percent": "9.5%"},),
    )
    target = tmp_path / "percentages.xlsx"
    module.write_finding_workbook(finding, None, target)
    sheet = openpyxl.load_workbook(target)["Items"]
    values = {sheet.cell(1, column).value: sheet.cell(2, column) for column in range(1, sheet.max_column + 1)}

    assert type(values["Runs"].value) is int and values["Runs"].value == 3
    assert values["vs theoretical (%)"].value == -32 and values["vs theoretical (%)"].number_format == '0"%"'
    assert values["redye_share"].value == pytest.approx(0.095) and values["redye_share"].number_format == "0.0%"
    assert values["Displayed percent"].value == "9.5%" and values["Displayed percent"].data_type == "s"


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
    book = openpyxl.load_workbook(target)
    sheet = book["Items"]
    rows = list(sheet.iter_rows(values_only=True))
    assert len(rows) == 13 and rows[0] == ("Excel row", "Detail", "Suggested fix") and rows[-1][0] == 21
    assert {r[2] for r in rows[1:]} == {"Delete the repeated rows"} and "12 rows" in shown[0][1]
    assert asked["initialfile"].startswith("listini_duplicate_rows_") and asked["initialfile"].endswith(".xlsx")
    problem = book["Problem"]
    assert problem.sheet_view.showGridLines is False
    assert problem["A1"].fill.fgColor.rgb.endswith("E8EEF5")
    assert sheet.freeze_panes == "A2" and sheet.sheet_view.showGridLines is False
    assert sheet.auto_filter.ref == sheet.dimensions
    assert sheet["A1"].fill.fgColor.rgb.endswith("16324F") and sheet["A2"].fill.fgColor.rgb.endswith("F1F5F9")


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


# --------------------------------------------------------------------- Production: the month table drives the other two
def production_tab(root):
    result = report(SAMPLE[0])
    result.insights = sample_insights()
    tab = make_tab(root, result)
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    return tab


def test_production_treeviews_center_columns_and_fill_their_frames(root):
    root.geometry("1500x900")
    tab = production_tab(root)
    tab.pages.select(1)
    trees = (tab.month_tree, tab.machine_tree, tab.customer_tree)
    assert pump(root, lambda: all(tree.winfo_width() > 100 for tree in trees))

    for tree in trees:
        columns = list(tree["columns"])
        assert all(str(tree.column(column, "anchor")) == "center" for column in columns)
        assert sum(int(tree.column(column, "width")) for column in columns) >= tree.winfo_width() - 10


def month_item(tab, label):
    return next(i for i, key in tab._month_keys.items() if key == label)


def select_month(root, tab, label):
    tab.month_tree.selection_set(month_item(tab, label))
    root.update()


def names(tree, column=0):
    return [tree.item(i, "values")[column] for i in tree.get_children()]


def test_the_month_table_starts_with_the_whole_period_pinned_and_shows_it_by_default(root):
    tab = production_tab(root)
    assert names(tab.month_tree) == ["All months", "2026-09", "2026-10"]
    assert tab.month_tree.selection() == (month_item(tab, "All months"),)
    assert names(tab.machine_tree) == ["MC04", "MC11"] and rows_of(tab.machine_tree)[0][1] == "300"
    assert "all months" in tab.machine_title.get() and "all months" in tab.customer_title.get()


def test_choosing_a_month_shows_that_months_machines_and_customers(root):
    tab = production_tab(root)
    select_month(root, tab, "2026-10")
    machines = {row[0]: row for row in rows_of(tab.machine_tree)}
    assert machines["MC04"][1] == "100" and machines["MC04"][2] == "73,597" and machines["MC04"][3] == "2.0%"
    assert machines["MC04"][5] == "5,000,000"
    customers = {row[0]: row for row in rows_of(tab.customer_tree)}
    assert customers["MED"][1:] == ("150", "15,000", "4.0%", "77", "6,000,000")
    assert "2026-10" in tab.machine_title.get() and "2026-10" in tab.customer_title.get()
    assert "customers with production in this month" in tab.customer_title.get()


def test_only_machines_without_monthly_runs_are_listed_with_zeros_and_greyed(root):
    tab = production_tab(root)
    select_month(root, tab, "2026-10")
    machines = {tab.machine_tree.item(i, "values")[0]: i for i in tab.machine_tree.get_children()}
    assert set(machines) == {"MC04", "MC11"}                                          # MC11 did not run in October
    assert tab.machine_tree.item(machines["MC11"], "values") == ("MC11", "0", "0", "0.0%", "0", "0")
    assert "idle" in tab.machine_tree.item(machines["MC11"], "tags") and "idle" not in tab.machine_tree.item(machines["MC04"], "tags")
    assert names(tab.customer_tree) == ["MED"]


def test_customers_of_a_month_are_ordered_by_their_re_dye_share(root):
    tab = production_tab(root)
    select_month(root, tab, "2026-09")
    assert names(tab.customer_tree) == ["EL KAMAL", "MED"]                           # 30% before 5%
    select_month(root, tab, "2026-10")
    assert names(tab.customer_tree) == ["MED"]


def test_a_customer_with_one_run_is_shown_in_that_month(root):
    import pandas as pd

    tab = production_tab(root)
    one_run = pd.DataFrame(
        {"runs": [1], "kg": [80.0], "redye_share": [0.0], "water_per_kg": [82.0], "consume_acqua": [1250.0]},
        index=pd.MultiIndex.from_tuples([("2026-10", "TINY")], names=["month", "customer"]),
    )
    tab._insights.customer_monthly = pd.concat([tab._insights.customer_monthly, one_run])
    select_month(root, tab, "2026-10")
    customers = {row[0]: row for row in rows_of(tab.customer_tree)}
    assert customers["TINY"] == ("TINY", "1", "80", "0.0%", "82", "1,250")
    assert "EL KAMAL" not in customers


def test_going_back_to_all_months_restores_the_whole_period(root):
    tab = production_tab(root)
    select_month(root, tab, "2026-10")
    select_month(root, tab, "All months")
    assert rows_of(tab.machine_tree)[0][1] == "300" and names(tab.customer_tree) == ["EL KAMAL", "MED"]


# --------------------------------------------------------------------- every table sorts by its column titles
def click_title(root, tree, column):
    root.tk.call(tree.heading(column, "command"))                                      # the same call a click on the title makes
    root.update()


def test_clicking_a_title_sorts_numbers_as_numbers_and_a_second_click_reverses(root):
    tab = production_tab(root)
    select_month(root, tab, "2026-09")
    click_title(root, tab.machine_tree, "runs")
    assert names(tab.machine_tree) == ["MC11", "MC04"]                                 # 12 before 200
    click_title(root, tab.machine_tree, "runs")
    assert names(tab.machine_tree) == ["MC04", "MC11"]
    click_title(root, tab.machine_tree, "machine")
    assert names(tab.machine_tree) == ["MC04", "MC11"]
    click_title(root, tab.machine_tree, "machine")
    assert names(tab.machine_tree) == ["MC11", "MC04"]


def test_numbers_with_commas_percent_and_signs_sort_by_value_and_empty_cells_are_always_last(root):
    key = DataAnalysisTab.sort_key
    assert sorted(["1,234", "300", "29%", "-282", "+5", "9"], key=key) == ["-282", "+5", "9", "29%", "300", "1,234"]
    assert key("abc") > key("999999") and key("Abc") == key("aBC")
    tab = production_tab(root)
    click_title(root, tab.machine_tree, "water")                                       # MC11 has no water ratio: its cell is empty
    assert names(tab.machine_tree) == ["MC04", "MC11"]
    click_title(root, tab.machine_tree, "water")
    assert names(tab.machine_tree) == ["MC04", "MC11"]                                 # still last when reversed


def test_the_whole_period_row_stays_on_top_when_the_month_table_is_sorted(root):
    tab = production_tab(root)
    click_title(root, tab.month_tree, "runs")
    assert names(tab.month_tree) == ["All months", "2026-10", "2026-09"]               # 79 before 260, the pinned row first
    click_title(root, tab.month_tree, "runs")
    assert names(tab.month_tree) == ["All months", "2026-09", "2026-10"]


def test_a_sort_is_kept_when_another_month_is_chosen(root):
    tab = production_tab(root)
    click_title(root, tab.machine_tree, "runs")                                        # fewest runs first: MC11 before MC04
    select_month(root, tab, "2026-09")
    assert names(tab.machine_tree) == ["MC11", "MC04"]
    select_month(root, tab, "2026-10")
    assert names(tab.machine_tree) == ["MC11", "MC04"] and tab.machine_tree._sorted == ("runs", False)   # MC11 idle: 0 runs


def test_the_sorted_column_shows_an_arrow(root):
    tab = production_tab(root)
    click_title(root, tab.machine_tree, "runs")
    assert tab.machine_tree.heading("runs", "text").endswith("\u25b2") and not tab.machine_tree.heading("kg", "text").endswith(("\u25b2", "\u25bc"))
    click_title(root, tab.machine_tree, "runs")
    assert tab.machine_tree.heading("runs", "text").endswith("\u25bc")
    click_title(root, tab.machine_tree, "kg")
    assert not tab.machine_tree.heading("runs", "text").endswith(("\u25b2", "\u25bc"))


def test_the_findings_list_sorts_by_severity_rank_and_by_count(root):
    tab = make_tab(root, report(*SAMPLE))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    tab.severity_filter.set("All")
    root.update()
    click_title(root, tab.tree, "severity")
    assert [tab.tree.set(i, "severity") for i in tab.tree.get_children()] == ["Info", "Low", "Medium", "High"]
    click_title(root, tab.tree, "severity")
    assert [tab.tree.set(i, "severity") for i in tab.tree.get_children()] == ["High", "Medium", "Low", "Info"]
    click_title(root, tab.tree, "count")
    assert [int(tab.tree.set(i, "count") or 0) for i in tab.tree.get_children()] == sorted(
        [int(tab.tree.set(i, "count") or 0) for i in tab.tree.get_children()])


def test_a_filter_change_keeps_the_findings_sort(root):
    tab = make_tab(root, report(*SAMPLE))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    tab.severity_filter.set("All")
    root.update()
    click_title(root, tab.tree, "finding")
    tab.severity_filter.set("Medium and above")
    root.update()
    assert titles(tab) == sorted(titles(tab), key=str.casefold)


# --------------------------------------------------------------------- colours
def test_each_table_has_its_own_pair_of_alternating_row_colours(root):
    tab = production_tab(root)
    colours = [(str(tree.tag_configure("even", "background")), str(tree.tag_configure("odd", "background")))
               for tree in (tab.month_tree, tab.machine_tree, tab.customer_tree)]
    assert len(set(colours)) == 3 and all(a != b and a and b for a, b in colours)
    rows = tab.machine_tree.get_children()
    assert "even" in tab.machine_tree.item(rows[0], "tags") and "odd" in tab.machine_tree.item(rows[1], "tags")


def test_the_stripes_follow_the_rows_after_a_sort(root):
    tab = production_tab(root)
    click_title(root, tab.machine_tree, "runs")
    parities = ["even" if "even" in tab.machine_tree.item(i, "tags") else "odd" for i in tab.machine_tree.get_children()]
    assert parities == ["even", "odd"]


def test_an_empty_page_has_nothing_in_the_linked_tables_and_no_error(root):
    tab = make_tab(root, report(SAMPLE[0]))
    tab.start()
    assert pump(root, lambda: tab.report is not None)
    assert rows_of(tab.month_tree) == [] and rows_of(tab.machine_tree) == [] and rows_of(tab.customer_tree) == []
    tab._on_month_selected()


def _shown(value, number_format):
    """The text Excel shows for *value* with one of the production sheets' number formats."""
    if value is None:
        return ""
    if number_format == "0.0%":
        return f"{value * 100:.1f}%"
    return f"{value:,.0f}" if number_format == "#,##0" else f"{value:.0f}"


def _sheet_rows(book, title):
    sheet = book[title]
    return [tuple(_shown(c.value, c.number_format) if c.value is None or isinstance(c.value, (int, float)) else c.value for c in row)
            for row in sheet.iter_rows(min_row=2)]


def test_every_production_sheet_equals_what_the_page_shows(root, tmp_path, monkeypatch):
    """Months / Machines / Customers for the whole period and for each month: the Excel sheets read like the three tables."""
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

    assert [tuple(c.value for c in book["Months"][1]), tuple(c.value for c in book["Machines"][1]),
            tuple(c.value for c in book["Customers"][1])] == [
        tuple(col[1] for col in tab._MONTH_COLUMNS), tuple(col[1] for col in tab._MACHINE_COLUMNS),
        tuple(col[1] for col in tab._CUSTOMER_COLUMNS)]

    assert _sheet_rows(book, "Months") == [tuple(v) for v in rows_of(tab.month_tree)]
    assert _sheet_rows(book, "Machines") == [tuple(v) for v in rows_of(tab.machine_tree)]
    assert _sheet_rows(book, "Customers") == [tuple(v) for v in rows_of(tab.customer_tree)]
    machines_by_month = _sheet_rows(book, "Machines by month")
    customers_by_month = _sheet_rows(book, "Customers by month")
    for month in ("2026-09", "2026-10"):
        select_month(root, tab, month)
        assert [row[1:] for row in machines_by_month if row[0] == month] == [tuple(v) for v in rows_of(tab.machine_tree)]
        assert [row[1:] for row in customers_by_month if row[0] == month] == [tuple(v) for v in rows_of(tab.customer_tree)]
