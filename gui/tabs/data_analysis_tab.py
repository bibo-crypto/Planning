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
        page = ttk.Frame(self.pages)
        self.pages.add(page, text="Production")
        self.production_note = tk.StringVar(value="Run the analysis to see the production figures.")
        ttk.Label(page, textvariable=self.production_note, wraplength=1000, justify="left").pack(
            side="top", fill="x", padx=6, pady=(6, 4))
        self.machine_tree = self._table(page, self._MACHINE_COLUMNS, height=11)
        lower = ttk.Frame(page)
        lower.pack(side="top", fill="both", expand=True, pady=(6, 0))
        left, right = ttk.Frame(lower), ttk.Frame(lower)
        left.pack(side="left", fill="both", expand=True, padx=(0, 4))
        right.pack(side="left", fill="both", expand=True, padx=(4, 0))
        ttk.Label(left, text="By month (a month with few runs is a partial month)").pack(anchor="w")
        self.month_tree = self._table(left, self._MONTH_COLUMNS, height=8)
        ttk.Label(right, text="Customers by re-dye share (30+ runs; the name before the first '-')").pack(anchor="w")
        self.customer_tree = self._table(right, self._CUSTOMER_COLUMNS, height=8)

    @staticmethod
    def _table(parent, columns, height: int) -> ttk.Treeview:
        frame = ttk.Frame(parent)
        frame.pack(side="top", fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings", height=height, selectmode="browse")
        for key, text, width, anchor in columns:
            tree.heading(key, text=text)
            tree.column(key, width=width, anchor=anchor, stretch=False)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return tree

    @staticmethod
    def _num(value, spec: str) -> str:
        if value is None or value != value:
            return ""
        text = format(value, spec)
        return "0" if text in ("-0", "+0") else text          # -0.4 rounds to "-0": say 0

    def _fill_production(self, insights) -> None:
        for tree in (self.machine_tree, self.month_tree, self.customer_tree):
            tree.delete(*tree.get_children())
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
        for name, row in insights.machines.iterrows():
            self.machine_tree.insert("", "end", values=(
                name, f"{int(row.runs):,}", num(row.kg, ",.0f"), num(row.avg_kg, ".0f"), num(row.median_over_min, "+.0f"),
                num(row.over_pct, "+.0f") + ("%" if row.over_pct == row.over_pct else ""), num(row.alarms_per_run, ".1f"),
                num(row.manual_per_run, ".1f"), num(row.redye_share, ".1%"), num(row.water_per_kg, ".0f")))
        for month, row in insights.months.iterrows():
            self.month_tree.insert("", "end", values=(month, f"{int(row.runs):,}", num(row.kg, ",.0f"), num(row.redye_share, ".1%"),
                                                     num(row.alarms_per_run, ".1f"), num(row.median_over_min, "+.0f")))
        for name, row in insights.customers.iterrows():
            self.customer_tree.insert("", "end", values=(name, f"{int(row.runs):,}", num(row.kg, ",.0f"), num(row.redye_share, ".1%")))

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
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        sheet.freeze_panes = "A2"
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
                for cell in extra[1]:
                    cell.font = Font(bold=True, color="FFFFFF")
                    cell.fill = header_fill
                extra.freeze_panes = "A2"
        safe_save_workbook(workbook, path)
