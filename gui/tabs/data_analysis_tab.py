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
from calculate.analysis.insights import insights_from_runs
from calculate.analysis.settings import make as make_settings
from gui.tree_fit import fit_columns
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
        for name, width, anchor in (("severity", 80, "w"), ("area", 120, "w"), ("finding", 640, "w"), ("count", 70, "e")):
            self.tree.column(name, width=width, anchor=anchor, stretch=(name == "finding"))
        scroll = ttk.Scrollbar(top, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        for severity, color in _ROW_COLORS.items():
            self.tree.tag_configure(severity.name, background=color)
        self._make_sortable(self.tree, {"severity": "Severity", "area": "Area", "finding": "Finding", "count": "Count"},
                            key_override={"severity": lambda text: (0, float({"High": 3, "Medium": 2, "Low": 1, "Info": 0}.get(text, -1)), "")})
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
        ("machine", "Machine", 70, "w"), ("runs", "Runs", 55, "e"), ("kg", "Kg", 75, "e"),
        ("redye", "Re-dye", 60, "e"), ("water", "Water/kg", 70, "e"), ("consume_acqua", "Consume acqua", 105, "e"))
    _MONTH_COLUMNS = (("month", "Month", 85, "w"), ("runs", "Runs", 50, "e"), ("kg", "Kg", 75, "e"),
                      ("redye", "Re-dye", 60, "e"), ("water", "Water/kg", 70, "e"),
                      ("consume_acqua", "Consume acqua", 105, "e"))
    _CUSTOMER_COLUMNS = (("customer", "Customer", 190, "w"), ("runs", "Runs", 55, "e"), ("kg", "Kg", 80, "e"),
                         ("redye", "Re-dye", 65, "e"), ("water", "Water/kg", 70, "e"),
                         ("consume_acqua", "Consume acqua", 105, "e"))
    ALL_MONTHS = "All months"
    # each table has its own two alternating row colours, and a coloured title bar of the same family
    _PALETTES = {"months": ("#e6f0fb", "#cfe1f7", "#1f4e8c"), "machines": ("#e8f5ea", "#d3ebd7", "#2c6e3a"),
                 "customers": ("#fdf0e0", "#f8dfbd", "#9a5a10")}

    def _build_production_page(self) -> None:
        page = ttk.Frame(self.pages)
        self.pages.add(page, text="Production")
        self.production_note = tk.StringVar(value="Run the analysis to see the production figures.")
        header = ttk.Frame(page)
        header.pack(side="top", fill="x", padx=6, pady=(6, 4))
        self.redye_frame = ttk.LabelFrame(header, text=" Re-dye rules ", padding=(8, 2))
        self.redye_frame.pack(side="left", anchor="n", padx=(0, 10))
        ttk.Label(self.redye_frame, text="Run the analysis first.").grid(row=0, column=0, sticky="w")
        self._redye_vars: dict[str, tk.BooleanVar] = {}
        self._redye_off: set[str] = set()                     # kept while the program is open
        note = ttk.Label(header, textvariable=self.production_note, wraplength=750, justify="left")
        note.pack(side="left", fill="x", expand=True, anchor="n")
        note.bind("<Configure>", lambda e: note.configure(wraplength=max(e.width - 4, 200)))
        panes = ttk.PanedWindow(page, orient="horizontal")
        panes.pack(side="top", fill="both", expand=True, pady=(2, 0))
        left = ttk.Frame(panes)
        panes.add(left, weight=2)
        self._title_bar(left, "months", "By month  -  click a month: the machines and customers follow it")
        self.month_tree = self._table(left, self._MONTH_COLUMNS, height=20, palette="months")
        right = ttk.PanedWindow(panes, orient="vertical")
        panes.add(right, weight=3)
        top, bottom = ttk.Frame(right), ttk.Frame(right)
        right.add(top, weight=3)
        right.add(bottom, weight=2)
        self.machine_title = tk.StringVar(value="Machines")
        self.customer_title = tk.StringVar(value="Customers")
        self._title_bar(top, "machines", variable=self.machine_title)
        self.machine_tree = self._table(top, self._MACHINE_COLUMNS, height=11, palette="machines")
        self._title_bar(bottom, "customers", variable=self.customer_title)
        self.customer_tree = self._table(bottom, self._CUSTOMER_COLUMNS, height=8, palette="customers")
        self.month_tree.bind("<<TreeviewSelect>>", self._on_month_selected)
        self._month_keys: dict[str, str] = {}
        self._insights = None

    def _title_bar(self, parent, palette: str, text: str = "", variable: tk.StringVar | None = None) -> None:
        colour = self._PALETTES[palette][2]
        label = tk.Label(parent, text=text, textvariable=variable, bg=colour, fg="white", anchor="w",
                         font=("Segoe UI", 10, "bold"), padx=8, pady=3)
        label.pack(side="top", fill="x")

    def _table(self, parent, columns, height: int, palette: str) -> ttk.Treeview:
        frame = ttk.Frame(parent)
        frame.pack(side="top", fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings", height=height, selectmode="browse")
        for key, text, width, anchor in columns:
            tree.column(key, width=width, anchor=anchor, stretch=False)
        self._make_sortable(tree, {c[0]: c[1] for c in columns})
        even, odd, _bar = self._PALETTES[palette]
        tree.tag_configure("even", background=even)
        tree.tag_configure("odd", background=odd)
        tree.tag_configure("idle", foreground="#8a8a8a")
        tree.tag_configure("pinned", font=("Segoe UI", 9, "bold"))
        vertical = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        horizontal = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        vertical.pack(side="right", fill="y")
        horizontal.pack(side="bottom", fill="x")
        tree.pack(side="left", fill="both", expand=True)
        return tree

    @staticmethod
    def _fit_table_columns(tree: ttk.Treeview) -> None:
        columns = list(tree["columns"])
        rows = (tree.item(item, "values") for item in tree.get_children(""))
        fit_columns(tree, columns, rows, fill=True)

    # --- sorting: click a column title to sort by it, click again to reverse
    def _make_sortable(self, tree: ttk.Treeview, titles: dict[str, str], key_override: dict | None = None) -> None:
        tree._titles = dict(titles)
        tree._key_override = dict(key_override or {})
        tree._sorted = None                                   # (column, reverse)
        for column, title in titles.items():
            tree.heading(column, text=title, command=lambda c=column, t=tree: self._sort_by(t, c))

    def _sort_by(self, tree: ttk.Treeview, column: str) -> None:
        current = tree._sorted
        tree._sorted = (column, not current[1]) if current and current[0] == column else (column, False)
        self.apply_sort(tree)

    @staticmethod
    def sort_key(text: str):
        """Numbers sort as numbers (1,234 / -282 / 29% / +5), anything else as text without regard to case."""
        cleaned = str(text).strip().replace(",", "").replace("%", "").replace("+", "")
        try:
            return (0, float(cleaned), "")
        except ValueError:
            return (1, 0.0, str(text).casefold())

    def apply_sort(self, tree: ttk.Treeview) -> None:
        """Order the rows by the column the person chose (empty cells always last), keep a pinned row on top, redo the stripes."""
        state = tree._sorted
        items = list(tree.get_children(""))
        if state:
            column, reverse = state
            key = tree._key_override.get(column, self.sort_key)
            pinned = [i for i in items if "pinned" in tree.item(i, "tags")]
            rest = [i for i in items if i not in pinned]
            filled = [i for i in rest if str(tree.set(i, column)).strip() != ""]
            blanks = [i for i in rest if i not in filled]
            filled.sort(key=lambda i: key(tree.set(i, column)), reverse=reverse)
            items = pinned + filled + blanks
            for position, item in enumerate(items):
                tree.move(item, "", position)
        for position, item in enumerate(items):
            tags = [t for t in tree.item(item, "tags") if t not in ("even", "odd")]
            if tree not in (getattr(self, "tree", None),):
                tags.append("even" if position % 2 == 0 else "odd")
            tree.item(item, tags=tuple(tags))
        for column, title in tree._titles.items():
            arrow = ""
            if state and state[0] == column:
                arrow = "  \u25bc" if state[1] else "  \u25b2"
            tree.heading(column, text=title + arrow)

    @staticmethod
    def _num(value, spec: str) -> str:
        if value is None or value != value:
            return ""
        text = format(value, spec)
        return "0" if text in ("-0", "+0") else text          # -0.4 rounds to "-0": say 0

    def _machine_values(self, name: str, row) -> tuple[tuple, bool]:
        """The cells of one machine row; a machine with no run in the period shows zeros (and is greyed)."""
        if row is None:
            return (name, "0", "0", "0.0%", "0", "0"), True
        num = self._num
        return (name, f"{int(row.runs):,}", num(row.kg, ",.0f"), num(row.redye_share, ".1%"),
                num(row.water_per_kg, ".0f"), num(row.consume_acqua, ",.0f")), False

    def _customer_values(self, name: str, row) -> tuple[tuple, bool]:
        if row is None:
            return (name, "0", "0", "0.0%", "0", "0"), True
        return (name, f"{int(row.runs):,}", self._num(row.kg, ",.0f"), self._num(row.redye_share, ".1%"),
                self._num(row.water_per_kg, ".0f"), self._num(row.consume_acqua, ",.0f")), False

    def _fill_production(self, insights, origin: str = "") -> None:
        for tree in (self.machine_tree, self.month_tree, self.customer_tree):
            tree.delete(*tree.get_children())
        self._insights = None
        self._month_keys = {}
        if insights is None:
            self.production_note.set("No production figures: the PRODUZIONE file was not found at the path stored when it was uploaded "
                                     "(for example after moving to another computer) or could not be read. Upload it again on this "
                                     "computer and run the analysis.")
            self.machine_title.set("Machines")
            self.customer_title.set("Customers")
            return
        self._insights = insights
        self._fill_redye_rules(insights)
        first = f"{insights.first_start:%d/%m/%Y}" if insights.first_start is not None else "?"
        last = f"{insights.last_start:%d/%m/%Y}" if insights.last_start is not None else "?"
        notes = [f"{insights.runs_used:,} runs from {first} to {last}; {insights.runs_with_times:,} have a theoretical and an actual time "
                 f"(the 'vs theo' columns use only those"
                 + (f"; {insights.runs_time_rebuilt:,} empty Actual times were rebuilt as Theoric + Time Diff" if insights.runs_time_rebuilt else "")
                 + ")."]
        if insights.runs_repaired:
            notes.append(f"{insights.runs_repaired:,} rows with misplaced cells were realigned first.")
        if insights.runs_excluded:
            notes.append(f"{insights.runs_excluded} rows that could not be realigned are left out.")
        if insights.alarms_recorded_from:
            notes.append(f"Alarm and manual-operation counts are averaged only over the months the machines logged them "
                         f"(from {insights.alarms_recorded_from}).")
        if not all(enabled for *_rule, enabled in insights.redye_rules):
            notes.append("Some re-dye rules are switched off: their runs count as normal production here and in the "
                         "export. The findings list still uses all the rules.")
        if insights.redye_signals:
            notes.append("Re-dye = " + "; ".join(f"{name} ({count:,})" for name, count in insights.redye_signals.items())
                         + (f". {insights.runs_blind_bath} blind baths (T.C) are not counted." if insights.runs_blind_bath else "."))
        if insights.redye_kg_excluded:
            notes.append(f"{insights.redye_kg_excluded:,.1f} kg from re-dye runs are excluded from production Kg totals (but remain in the Re-dye share).")
        if insights.water_rows_excluded:
            notes.append(f"{insights.water_rows_excluded:,} runs have no valid weight or water consumption and are left out of Water / kg.")
        if insights.water_rows_imputed:
            notes.append(f"{insights.water_rows_imputed:,} zero Consume acqua values were filled using the median for the same machine and Codice.")
        notes.append("Negative time = faster than theoretical. Machines with no run in the chosen month show zeros (greyed); "
                     "customers appear only in months when they had production. Click a column title to sort; click again to reverse.")
        if origin == "SQLite snapshot":
            notes.append("Figures come from the data stored in SQLite when the file was uploaded (the file itself is not needed).")
        self.production_note.set(" ".join(notes))

        # the base table: one pinned row for the whole period, then a row per month
        num = self._num
        plant = insights.plant
        overall = self.month_tree.insert("", "end", values=(
            self.ALL_MONTHS, f"{insights.runs_used:,}", num(float(insights.machines["kg"].sum()) if not insights.machines.empty else None, ",.0f"),
            num(plant.get("redye_share"), ".1%"), num(plant.get("water_per_kg"), ".0f"),
            num(plant.get("consume_acqua"), ",.0f")),
            tags=("pinned",))
        self._month_keys[overall] = self.ALL_MONTHS
        for month, row in insights.months.iterrows():
            item = self.month_tree.insert("", "end", values=(
                month, f"{int(row.runs):,}", num(row.kg, ",.0f"), num(row.redye_share, ".1%"), num(row.water_per_kg, ".0f"),
                num(row.consume_acqua, ",.0f")))
            self._month_keys[item] = month
        self.apply_sort(self.month_tree)
        self._fit_table_columns(self.month_tree)
        self.month_tree.selection_set(overall)                # shows the whole period; the handler fills the other two tables

    # ------------------------------------------------------------------ re-dye rules
    def _fill_redye_rules(self, insights) -> None:
        """One checkbox per rule, each on its own row, with the number of runs the rule marks."""
        for child in self.redye_frame.winfo_children():
            child.destroy()
        self._redye_vars = {}
        for row, (key, label, count, enabled) in enumerate(insights.redye_rules):
            variable = tk.BooleanVar(master=self, value=enabled)
            self._redye_vars[key] = variable
            ttk.Checkbutton(self.redye_frame, text=f"{label}  ({count:,})", variable=variable,
                            command=self._on_redye_rules_changed).grid(row=row, column=0, sticky="w")

    def _on_redye_rules_changed(self) -> None:
        """Recompute the Production figures (and what Export writes) with the ticked rules only."""
        if self._insights is None or self._insights.runs is None:
            return
        self._redye_off = {key for key, variable in self._redye_vars.items() if not variable.get()}
        selection = self.month_tree.selection()
        month = self._month_keys.get(selection[0]) if selection else None
        insights = self._apply_redye_choice(self._insights)
        self.report.insights = insights
        self._fill_production(insights, self.report.insights_origin)
        for item, key in self._month_keys.items():
            if key == month:
                self.month_tree.selection_set(item)

    def _apply_redye_choice(self, insights):
        if insights is None or insights.runs is None:
            return insights
        settings = make_settings(redye_disabled_rules=tuple(sorted(self._redye_off)))
        return insights_from_runs(insights.runs, settings)

    def _on_month_selected(self, _event=None) -> None:
        selection = self.month_tree.selection()
        if selection and selection[0] in self._month_keys:
            self._fill_month_details(self._month_keys[selection[0]])

    def _fill_month_details(self, month: str) -> None:
        """Machines and customers for *month* (or the whole period), showing monthly customers only when active."""
        insights = self._insights
        if insights is None:
            return
        whole = month == self.ALL_MONTHS
        label = "all months" if whole else month
        self.machine_title.set(f"Machines  -  {label}")
        customer_title = f"Customers  -  {label}"
        if whole:
            customer_title += f"  (customers with {self._min_runs_label()} runs in the whole file)"
        else:
            customer_title += "  (customers with production in this month)"
        self.customer_title.set(customer_title)
        for tree in (self.machine_tree, self.customer_tree):
            tree.delete(*tree.get_children())

        machine_rows = []
        for name in insights.machines.index:
            if whole:
                row = insights.machines.loc[name]
            else:
                key = (month, name)
                row = insights.machines_by_month.loc[key] if key in insights.machines_by_month.index else None
            machine_rows.append((name, row))
        for name, row in machine_rows:
            values, idle = self._machine_values(name, row)
            self.machine_tree.insert("", "end", values=values, tags=("idle",) if idle else ())
        self.apply_sort(self.machine_tree)
        self._fit_table_columns(self.machine_tree)

        customer_rows = []
        if whole:
            for name in insights.customers.index:
                row = insights.customers.loc[name]
                customer_rows.append((name, row))
        else:
            monthly = getattr(insights, "customer_monthly", None)
            if monthly is None or monthly.empty:
                monthly = getattr(insights, "customers_by_month", None)
            if monthly is not None and not monthly.empty:
                customer_rows.extend(
                    (name, row)
                    for (row_month, name), row in monthly.iterrows()
                    if str(row_month) == month
                )
        customer_rows.sort(key=lambda pair: ((pair[1] is None), -(pair[1].redye_share if pair[1] is not None and pair[1].redye_share == pair[1].redye_share else 0),
                                              -(pair[1].runs if pair[1] is not None else 0), pair[0]))
        for name, row in customer_rows:
            values, idle = self._customer_values(name, row)
            self.customer_tree.insert("", "end", values=values, tags=("idle",) if idle else ())
        self.apply_sort(self.customer_tree)
        self._fit_table_columns(self.customer_tree)

    @staticmethod
    def _min_runs_label() -> str:
        from calculate.analysis.settings import make
        return f"{make().min_runs}+"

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
        if self._redye_off:                        # a new run keeps the boxes the person had unticked
            report.insights = self._apply_redye_choice(report.insights)
        self._fill_production(getattr(report, "insights", None), getattr(report, "insights_origin", ""))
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
        self.apply_sort(self.tree)                              # keeps the column the person last sorted by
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
        # The production tables are the ones the Production page shows: same columns, headers, order and rounding.
        from calculate.analysis.production_export import production_sheets
        for table in production_sheets(getattr(report, "insights", None)):
            extra = workbook.create_sheet(table.title)
            extra.append(list(table.headers))
            for row in table.rows:
                extra.append(list(row))
            for column_index, number_format in enumerate(table.formats, start=1):
                if number_format:
                    for row_index in range(2, extra.max_row + 1):
                        extra.cell(row_index, column_index).number_format = number_format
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
