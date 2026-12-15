"""Data Analysis page: runs the read-only checks of calculate/analysis and shows what they found.

The page only displays.  Nothing here changes the program's data; the analysis runs on a worker
thread (reading the source workbooks takes 10-20 seconds) and the result is handed back to the
UI thread with ``post_to_ui``.
"""
from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable

import pandas as pd

from calculate.analysis.engine import run_analysis
from calculate.analysis.extract import safe_file_name, write_finding_workbook
from calculate.analysis.findings import AnalysisReport, Finding, Severity
from utility.ui_thread import post_to_ui
from utility.utils import logger

_ROW_COLORS = {
    Severity.HIGH: "#fde2e2",
    Severity.MEDIUM: "#fff1cc",
    Severity.LOW: "#e8f1fd",
    Severity.INFO: "#f1f3f5",
}
_FILTERS = ("All", "High", "Medium and above", "Low and above")
_FILTER_MIN = {"All": Severity.INFO, "High": Severity.HIGH, "Medium and above": Severity.MEDIUM,
               "Low and above": Severity.LOW}
_HINT = ("Press 'Run analysis'. It reads the source files and the program's own data (about 15 seconds) "
         "and changes nothing.")


class DataAnalysisTab(ttk.Frame):
    """Findings list on top, the selected finding's detail below."""

    def __init__(self, master, open_page: Callable[[str], bool] | None = None,
                 runner: Callable[..., AnalysisReport] = run_analysis):
        super().__init__(master)
        self._open_page = open_page
        self._runner = runner
        self._running = False
        self.report: AnalysisReport | None = None
        self._shown: dict[str, Finding] = {}      # tree item id -> finding

        self.severity_filter = tk.StringVar(value="Medium and above")
        self.search_var = tk.StringVar()
        self.status_var = tk.StringVar(value=_HINT)
        self.counts_var = tk.StringVar(value="")

        self._build_toolbar()
        self._build_body()
        self.severity_filter.trace_add("write", lambda *_: self._fill_tree())
        self.search_var.trace_add("write", lambda *_: self._fill_tree())

    # ------------------------------------------------------------------ layout
    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self)
        bar.pack(side="top", fill="x", padx=8, pady=(8, 2))
        self.run_button = ttk.Button(bar, text="▶ Run analysis", command=self.start)
        self.run_button.pack(side="left", padx=(0, 6))
        # ttk.Button is the app's RoundedButton, which takes its state from configure(), not from the constructor
        self.export_button = ttk.Button(bar, text="📤 Export to Excel", command=self.export)
        self.export_button.configure(state="disabled")
        self.export_button.pack(side="left", padx=4)
        ttk.Label(bar, text="Show:").pack(side="left", padx=(18, 4))
        ttk.Combobox(bar, textvariable=self.severity_filter, values=_FILTERS, state="readonly", width=17).pack(side="left")
        ttk.Label(bar, text="Search:").pack(side="left", padx=(14, 4))
        ttk.Entry(bar, textvariable=self.search_var, width=26).pack(side="left")

        status = ttk.Frame(self)
        status.pack(side="top", fill="x", padx=8, pady=(2, 4))
        self.progress = ttk.Progressbar(status, mode="determinate", maximum=100, length=160)
        self.progress.pack(side="left", padx=(0, 8))
        ttk.Label(status, textvariable=self.status_var).pack(side="left")
        ttk.Label(status, textvariable=self.counts_var, font=("Segoe UI", 9, "bold")).pack(side="right")

    def _build_body(self) -> None:
        self.pages = ttk.Notebook(self)
        self.pages.pack(side="top", fill="both", expand=True, padx=8, pady=(0, 8))
        findings_page = ttk.Frame(self.pages)
        self.pages.add(findings_page, text="Findings and decisions")
        self._build_production_page()
        panes = ttk.PanedWindow(findings_page, orient="vertical")
        panes.pack(side="top", fill="both", expand=True, pady=(6, 0))

        top = ttk.Frame(panes)
        columns = ("severity", "area", "finding", "count")
        self.tree = ttk.Treeview(top, columns=columns, show="headings", selectmode="browse", height=12)
        for name, text, width, anchor in (("severity", "Severity", 80, "w"), ("area", "Area", 120, "w"),
                                          ("finding", "Finding", 640, "w"), ("count", "Count", 70, "e")):
            self.tree.heading(name, text=text)
            self.tree.column(name, width=width, anchor=anchor, stretch=(name == "finding"))
        scroll = ttk.Scrollbar(top, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        for severity, color in _ROW_COLORS.items():
            self.tree.tag_configure(severity.name, background=color)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show_detail())
        panes.add(top, weight=3)

        bottom = ttk.Frame(panes)
        text_frame = ttk.Frame(bottom)
        text_frame.pack(side="top", fill="both", expand=True)
        self.detail = tk.Text(text_frame, height=9, wrap="word", state="disabled", relief="solid", borderwidth=1,
                              font=("Segoe UI", 10), padx=8, pady=6)
        detail_scroll = ttk.Scrollbar(text_frame, orient="vertical", command=self.detail.yview)
        self.detail.configure(yscrollcommand=detail_scroll.set)
        self.detail.tag_configure("head", font=("Segoe UI", 10, "bold"))
        self.detail.pack(side="left", fill="both", expand=True)
        detail_scroll.pack(side="right", fill="y")
        buttons = ttk.Frame(bottom)
        buttons.pack(side="top", fill="x", pady=(4, 0))
        self.extract_button = ttk.Button(buttons, text="📄 Extract this problem to Excel", command=self.extract_selected)
        self.extract_button.configure(state="disabled")
        self.extract_button.pack(side="left")
        self.goto_button = ttk.Button(buttons, text="Go to page", command=self._go_to_page)
        self.goto_button.configure(state="disabled")
        self.goto_button.pack(side="right")
        panes.add(bottom, weight=2)

    # ------------------------------------------------------------------ production figures
    _MACHINE_COLUMNS = (
        ("machine", "Machine", 80, "w"), ("runs", "Runs", 60, "e"), ("kg", "Kg", 90, "e"), ("avg_kg", "Kg / run", 75, "e"),
        ("over", "Median vs theoretical (min)", 190, "e"), ("pct", "vs theoretical", 110, "e"),
        ("alarms", "Alarms / run", 100, "e"), ("manual", "Manual ops / run", 125, "e"),
        ("redye", "Re-dye", 75, "e"), ("water", "Water / kg", 90, "e"))
    _MONTH_COLUMNS = (("month", "Month", 80, "w"), ("runs", "Runs", 60, "e"), ("kg", "Kg", 90, "e"),
                      ("redye", "Re-dye", 70, "e"), ("alarms", "Alarms / run", 100, "e"), ("over", "Median vs theo (min)", 160, "e"))
    _CUSTOMER_COLUMNS = (("customer", "Customer", 200, "w"), ("runs", "Runs", 60, "e"), ("kg", "Kg", 90, "e"),
                         ("redye", "Re-dye", 70, "e"))

    def _build_production_page(self) -> None:
        style = ttk.Style(self)
        style.configure("Analysis.Treeview", background="#f8fafc", fieldbackground="#f8fafc",
                        foreground="#243447", rowheight=27, font=("Segoe UI", 9))
        style.configure("Analysis.Treeview.Heading", background="#16324f", foreground="#ffffff",
                        font=("Segoe UI", 9, "bold"), padding=(7, 6))
        style.map("Analysis.Treeview", background=[("selected", "#2563eb")],
                  foreground=[("selected", "#ffffff")])
        page = ttk.Frame(self.pages)
        self.pages.add(page, text="Production")
        self.production_note = tk.StringVar(value="Run the analysis to see the production figures.")
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        note = ttk.Label(page, textvariable=self.production_note, wraplength=1100, justify="left")
        note.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 6))

        panes = ttk.PanedWindow(page, orient="vertical")
        panes.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        month_panel = ttk.LabelFrame(panes, text="By Month - primary production view", padding=8)
        self.month_tree = self._table(month_panel, self._MONTH_COLUMNS, height=10)
        panes.add(month_panel, weight=3)
        self.month_tree.bind("<<TreeviewSelect>>", lambda _event: self._apply_selected_production_month())

        lower = ttk.Frame(panes)
        lower.columnconfigure(0, weight=1)
        lower.columnconfigure(1, weight=1)
        lower.rowconfigure(0, weight=1)
        left = ttk.LabelFrame(lower, text="By Customer - selected month", padding=8)
        right = ttk.LabelFrame(lower, text="By Machine - selected month", padding=8)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 4))
        right.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        _CUSTOMER_MONTH_COLUMNS = (("customer", "Customer", 220, "w"), ("runs", "Runs", 70, "e"),
                                   ("kg", "Kg", 100, "e"), ("redye", "Re-dye", 80, "e"))
        self.customer_tree = self._table(left, _CUSTOMER_MONTH_COLUMNS, height=7)
        _MACHINE_MONTH_COLUMNS = (("machine", "Machine", 90, "w"), ("runs", "Runs", 55, "e"),
                                   ("kg", "Kg", 80, "e"), ("over", "Median time difference (min)", 180, "e"),
                                   ("pct", "vs theoretical", 105, "e"), ("redye", "Re-dye", 75, "e"))
        self.machine_tree = self._table(right, _MACHINE_MONTH_COLUMNS, height=7)
        panes.add(lower, weight=2)
        self._production_month = ""
        self._production_insights = None

        for tree, ctype in (
            (self.month_tree, {"month": "date", "runs": "number", "kg": "number",
                               "redye": "number", "alarms": "number", "over": "number"}),
            (self.customer_tree, {"customer": "text", "runs": "number", "kg": "number", "redye": "number"}),
            (self.machine_tree, {"machine": "text", "runs": "number", "kg": "number", "over": "number",
                                 "pct": "number", "redye": "number"}),
        ):
            self._make_tree_sortable(tree, ctype)
            for index, item in enumerate(tree.get_children()):
                tree.item(item, tags=("evenrow" if index % 2 == 0 else "oddrow",))
            tree.tag_configure("evenrow", background="#ffffff")
            tree.tag_configure("oddrow", background="#eef4fb")

    @staticmethod
    def _table(parent, columns, height: int) -> ttk.Treeview:
        frame = ttk.Frame(parent)
        frame.pack(side="top", fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings", height=height,
                            selectmode="browse", style="Analysis.Treeview")
        for key, text, width, anchor in columns:
            tree.heading(key, text=text)
            tree.column(key, width=width, anchor=anchor, stretch=False)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return tree

    def _make_tree_sortable(self, tree: ttk.Treeview, types: dict[str, str]) -> None:
        sort_state = {}
        tree._production_sort_methods = {}

        def sort_by(column):
            ascending = sort_state.get(column, True)
            children = list(tree.get_children(""))
            ctype = types.get(column, "text")

            def value(item):
                text = str(tree.set(item, column)).strip()
                if ctype == "number":
                    cleaned = text.replace(",", "").replace("%", "").replace("+", "")
                    try:
                        return float(cleaned)
                    except ValueError:
                        return 0.0
                if ctype == "date":
                    parsed = pd.to_datetime(text, errors="coerce")
                    return parsed.value if not pd.isna(parsed) else 0
                return text.casefold()

            children.sort(key=value, reverse=not ascending)
            for position, item in enumerate(children):
                tree.move(item, "", position)
                tree.item(item, tags=("evenrow" if position % 2 == 0 else "oddrow",))
            sort_state[column] = not ascending

        for column in tree["columns"]:
            heading = tree.heading(column)["text"]
            tree.heading(column, text=heading, command=lambda c=column: sort_by(c))
            tree._production_sort_methods[column] = sort_by

    @staticmethod
    def _num(value, spec: str) -> str:
        if value is None or value != value:
            return ""
        text = format(value, spec)
        return "0" if text in ("-0", "+0") else text          # -0.4 rounds to "-0": say 0

    def _fill_production(self, insights) -> None:
        for tree in (self.machine_tree, self.month_tree, self.customer_tree):
            tree.delete(*tree.get_children())
        self._production_insights = insights
        self._production_month = ""
        if insights is None:
            self.production_note.set("No production figures: the PRODUZIONE file was not found at the path stored when it was uploaded "
                                     "(for example after moving to another computer) or could not be read. Upload it again on this "
                                     "computer and run the analysis.")
            return
        num = self._num
        first = f"{insights.first_start:%d/%m/%Y}" if insights.first_start is not None else "?"
        last = f"{insights.last_start:%d/%m/%Y}" if insights.last_start is not None else "?"
        notes = [f"{insights.runs_used:,} runs from {first} to {last}; {insights.runs_with_times:,} have a theoretical and an actual time "
                 f"(the 'vs theoretical' columns use only those"
                 + (f"; {insights.runs_time_rebuilt:,} empty Actual times were rebuilt as Theoric + Time Diff" if insights.runs_time_rebuilt else "")
                 + ")."]
        if insights.runs_repaired:
            notes.append(f"{insights.runs_repaired:,} rows with misplaced cells were realigned first.")
        if insights.runs_excluded:
            notes.append(f"{insights.runs_excluded} rows that could not be realigned are left out.")
        if insights.alarms_recorded_from:
            notes.append(f"Alarm and manual-operation counts are averaged only over the months the machines logged them "
                         f"(from {insights.alarms_recorded_from}).")
        if insights.redye_signals:
            notes.append("Re-dye = " + "; ".join(f"{name} ({count:,})" for name, count in insights.redye_signals.items())
                         + (f". {insights.runs_blind_bath} blind baths (T.C) are not counted." if insights.runs_blind_bath else "."))
        notes.append("Negative time = faster than theoretical.")
        self.production_note.set(" ".join(notes))
        for month, row in insights.months.iterrows():
            self.month_tree.insert("", "end", values=(month, f"{int(row.runs):,}", num(row.kg, ",.0f"), num(row.redye_share, ".1%"),
                                                     num(row.alarms_per_run, ".1f"), num(row.median_over_min, "+.0f")))
        for index, item in enumerate(self.month_tree.get_children()):
            self.month_tree.item(item, tags=("evenrow" if index % 2 == 0 else "oddrow",))
        if self.month_tree.get_children():
            first = self.month_tree.get_children()[0]
            self.month_tree.selection_set(first)
            self.month_tree.focus(first)
            self._production_month = str(self.month_tree.set(first, "month"))
            self._apply_selected_production_month()

    def _apply_selected_production_month(self) -> None:
        insights = getattr(self, "_production_insights", None)
        if insights is None:
            return
        selected = self.month_tree.selection()
        if not selected:
            return
        month = str(self.month_tree.set(selected[0], "month"))
        self._production_month = month
        self.customer_tree.delete(*self.customer_tree.get_children())
        self.machine_tree.delete(*self.machine_tree.get_children())

        monthly_customers = getattr(insights, "customer_monthly", pd.DataFrame())
        customer_names = list(getattr(insights, "customers_all", pd.DataFrame()).index)
        if not customer_names:
            customer_names = list(getattr(insights, "customers", pd.DataFrame()).index)
        for name in customer_names:
            row = None
            if not monthly_customers.empty:
                try:
                    row = monthly_customers.loc[(month, name)]
                except (KeyError, IndexError):
                    pass
            runs = int(row["runs"]) if row is not None and pd.notna(row["runs"]) else 0
            if runs == 0:
                continue
            kg = float(row["kg"]) if row is not None and pd.notna(row["kg"]) else 0.0
            redye = float(row["redye_share"]) if row is not None and pd.notna(row["redye_share"]) else 0.0
            item = self.customer_tree.insert("", "end", values=(name, f"{runs:,}", self._num(kg, ",.0f"), self._num(redye, ".1%")))
            self.customer_tree.item(item, tags=("evenrow",))
        monthly_machines = getattr(insights, "machine_monthly", pd.DataFrame())
        machine_names = list(insights.machines.index)
        for name in machine_names:
            row = None
            if not monthly_machines.empty:
                try:
                    row = monthly_machines.loc[(month, name)]
                except (KeyError, IndexError):
                    pass
            runs = int(row["runs"]) if row is not None and pd.notna(row["runs"]) else 0
            kg = float(row["kg"]) if row is not None and pd.notna(row["kg"]) else 0.0
            redye = float(row["redye_share"]) if row is not None and pd.notna(row["redye_share"]) else 0.0
            median_over = row.get("median_over_min") if row is not None else None
            over_pct = row.get("over_pct") if row is not None else None
            item = self.machine_tree.insert("", "end", values=(
                name, f"{runs:,}", self._num(kg, ",.0f"), self._num(median_over, "+.0f"),
                self._num(over_pct, "+.0f") + ("%" if pd.notna(over_pct) else ""),
                self._num(redye, ".1%"),
            ))
            self.machine_tree.item(item, tags=("evenrow",))
        for tree in (self.customer_tree, self.machine_tree):
            for index, item in enumerate(tree.get_children()):
                tree.item(item, tags=("evenrow" if index % 2 == 0 else "oddrow",))

    # ------------------------------------------------------------------ running
    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self.run_button.configure(state="disabled")
        self.progress["value"] = 0
        self.status_var.set("Starting...")

        def progress(message: str, fraction: float) -> None:
            post_to_ui(self, self._set_progress, message, fraction)

        def worker() -> None:
            try:
                report = self._runner(progress=progress)
            except Exception as exc:  # noqa: BLE001 -- the worker must always hand something back to the UI
                logger.exception("Data Analysis run failed")
                post_to_ui(self, self._run_failed, str(exc), on_dropped=self._release, retry_for=60)
                return
            # the person waited for this result: keep trying while a dialog has the main thread (see post_to_ui)
            post_to_ui(self, self._show_report, report, on_dropped=self._release, retry_for=60)

        threading.Thread(target=worker, name="data-analysis", daemon=True).start()

    def _release(self) -> None:
        self._running = False

    def _set_progress(self, message: str, fraction: float) -> None:
        if self.winfo_exists():
            self.progress["value"] = int(fraction * 100)
            self.status_var.set(message)

    def _run_failed(self, message: str) -> None:
        self._running = False
        if not self.winfo_exists():
            return
        self.run_button.configure(state="normal")
        self.status_var.set(f"The analysis stopped: {message}")

    def _show_report(self, report: AnalysisReport) -> None:
        self._running = False
        if not self.winfo_exists():
            return
        self.report = report
        self.run_button.configure(state="normal")
        self.export_button.configure(state="normal" if report.findings else "disabled")
        self.progress["value"] = 100
        counts = report.counts()
        self.counts_var.set("   ".join(f"{s.label}: {counts[s]}" for s in (Severity.HIGH, Severity.MEDIUM, Severity.LOW, Severity.INFO)))
        skipped = len(report.failures) + len(report.unreadable)
        took = (report.finished_at - report.started_at).total_seconds() if report.finished_at else 0
        stamp = f" — {report.finished_at:%d/%m/%Y %H:%M}" if report.finished_at else ""
        self.status_var.set(
            f"{len(report.checks_run)} checks ran in {took:.0f}s"
            + (f"; {skipped} could not run (listed below)" if skipped else "") + stamp
        )
        self._fill_production(getattr(report, "insights", None))
        self._fill_tree()

    # ------------------------------------------------------------------ list
    def _visible_findings(self) -> list[Finding]:
        if self.report is None:
            return []
        minimum = _FILTER_MIN.get(self.severity_filter.get(), Severity.INFO)
        query = self.search_var.get().strip().casefold()
        result = []
        for finding in self.report.sorted_findings():
            if finding.severity < minimum:
                continue
            if query and query not in " ".join((finding.title, finding.area, finding.source, finding.detail,
                                                " ".join(finding.examples))).casefold():
                continue
            result.append(finding)
        return result

    def _fill_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._shown.clear()
        findings = self._visible_findings()
        for finding in findings:
            item = self.tree.insert("", "end", values=(finding.severity.label, finding.area, finding.title,
                                                       f"{finding.count:,}" if finding.count else ""),
                                    tags=(finding.severity.name,))
            self._shown[item] = finding
        if findings:
            first = self.tree.get_children()[0]
            self.tree.selection_set(first)
        else:
            self._set_detail(
                "Nothing to show with this filter." if self.report is not None else _HINT)
            self.goto_button.configure(state="disabled")
            self.extract_button.configure(state="disabled")

    # ------------------------------------------------------------------ detail
    def _selected(self) -> Finding | None:
        selection = self.tree.selection()
        return self._shown.get(selection[0]) if selection else None

    def _show_detail(self) -> None:
        finding = self._selected()
        if finding is None:
            return
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("end", f"{finding.title}\n\n", "head")
        self.detail.insert("end", "What it means\n", "head")
        self.detail.insert("end", f"{finding.detail}\n\n")
        if finding.examples:
            shown = len(finding.examples)
            more = f" (first {shown} of {finding.count:,}; 'Extract this problem to Excel' has all of them)" if finding.count > shown else ""
            self.detail.insert("end", f"Evidence{more}\n", "head")
            self.detail.insert("end", "\n".join(f"  • {line}" for line in finding.examples) + "\n\n")
        self.detail.insert("end", "What to do\n", "head")
        self.detail.insert("end", finding.action)
        self.detail.configure(state="disabled")
        self.goto_button.configure(state="normal" if (finding.page and self._open_page) else "disabled")
        self.extract_button.configure(state="normal")

    def _set_detail(self, text: str) -> None:
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("end", text)
        self.detail.configure(state="disabled")

    def _go_to_page(self) -> None:
        finding = self._selected()
        if finding is None or not finding.page or self._open_page is None:
            return
        if not self._open_page(finding.page):
            messagebox.showinfo("Data Analysis", f"The page '{finding.page}' could not be opened from here.", parent=self)

    def extract_selected(self) -> None:
        """Write every row of the selected problem, with its suggested fix, to an Excel file."""
        finding = self._selected()
        if finding is None:
            return
        path = filedialog.asksaveasfilename(
            parent=self, defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")], initialfile=safe_file_name(finding))
        if not path:
            return
        try:
            rows = write_finding_workbook(finding, self.report, Path(path))
        except Exception as exc:  # noqa: BLE001 -- show the reason to the person instead of a traceback
            logger.exception("Data Analysis extract failed")
            messagebox.showerror("Extract failed", str(exc), parent=self)
            return
        messagebox.showinfo("Completed", f"{rows:,} rows written to:\n{path}", parent=self)

    # ------------------------------------------------------------------ export
    def export(self) -> None:
        if self.report is None or not self.report.findings:
            return
        path = filedialog.asksaveasfilename(
            parent=self, defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")],
            initialfile=f"Data_Analysis_{self.report.started_at:%Y%m%d_%H%M}.xlsx")
        if not path:
            return
        try:
            self._write_workbook(Path(path), self.report)
        except Exception as exc:  # noqa: BLE001 -- show the reason to the person instead of a traceback
            logger.exception("Data Analysis export failed")
            messagebox.showerror("Export failed", str(exc), parent=self)
            return
        messagebox.showinfo("Completed", f"Export completed successfully:\n{path}", parent=self)

    @staticmethod
    def _write_workbook(path: Path, report: AnalysisReport) -> None:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from utility.excel_io import safe_save_workbook

        frame = report.to_frame()
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Findings"
        sheet.append(list(frame.columns))
        for row in frame.itertuples(index=False):
            sheet.append(list(row))
        header_fill = PatternFill("solid", fgColor="16324F")
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
        widths = {"Severity": 10, "Area": 16, "Source": 12, "Check": 34, "Finding": 60, "Count": 9,
                  "What it means": 70, "What to do": 50, "Evidence": 60, "Page": 14}
        for index, name in enumerate(frame.columns, start=1):
            sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = widths.get(name, 14)
        insights = getattr(report, "insights", None)
        if insights is not None:
            for title, table, label in (("Machines", insights.machines, "Machine"), ("Months", insights.months, "Month"),
                                        ("Customers", insights.customers, "Customer")):
                if table is None or table.empty:
                    continue
                extra = workbook.create_sheet(title)
                extra.append([label] + [str(c) for c in table.columns])
                for name, row in table.iterrows():
                    extra.append([str(name)] + [None if v != v else float(v) for v in row.tolist()])
        stripe_fill = PatternFill("solid", fgColor="F1F5F9")
        header_font = Font(name="Aptos", bold=True, color="FFFFFF")
        body_font = Font(name="Aptos", size=10, color="243447")
        for current in workbook.worksheets:
            current.sheet_view.showGridLines = False
            current.freeze_panes = "A2" if current.max_row > 1 else "A1"
            if current.max_row and current.max_column:
                current.auto_filter.ref = current.dimensions
            for cell in current[1]:
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            current.row_dimensions[1].height = 30
            for row_index, row in enumerate(current.iter_rows(min_row=2), start=2):
                for cell in row:
                    cell.font = body_font
                    cell.alignment = Alignment(vertical="top", wrap_text=True)
                    if row_index % 2 == 0:
                        cell.fill = stripe_fill
            if current.title != "Findings":
                for column_index in range(1, current.max_column + 1):
                    letter = current.cell(row=1, column=column_index).column_letter
                    header_text = str(current.cell(row=1, column=column_index).value or "")
                    width = max(
                        [len(header_text)]
                        + [len(str(current.cell(row, column_index).value or ""))
                           for row in range(2, min(current.max_row, 250) + 1)]
                    )
                    current.column_dimensions[letter].width = min(max(width + 2, 12), 42)
        safe_save_workbook(workbook, path)
