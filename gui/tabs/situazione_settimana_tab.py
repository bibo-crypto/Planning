"""
situazione_settimana_tab.py
Weekly Customer x Machine dyed-weight summary, embedded as the "Situazione
Settimana" tab. Shares its DFM and Produzione file uploads with the
Situazione tab (situazione_tab.py) via dfm_lookup.py / prod_lookup.py --
upload either file on either page and both pick it up automatically.
"""
import os
import threading
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from typing import Callable
import pandas as pd

import parsers.situazione_loaders as data_loaders
from calculate import situazione_settimana as logic
from gui.tabs.situazione_tab import SourceRow
from parsers.dfm_lookup import build_dfm_lookup, load_dfm_cache, save_dfm_cache, save_dfm_workbook
from parsers.prod_lookup import load_prod_cache, save_prod_cache
from utility.excel_io import safe_save_workbook
from utility.path_manager import source_path, save_source
from utility.utils import logger
from utility.ui_thread import post_to_ui

SOURCE_LABELS = {"dfm": "Machine data (DFM)", "data_prod": "Production data"}
COLUMNS = ["cliente", "week_of_year", "machine_name", "total_peso", "batch_count"]
HEADERS = {"cliente": "Cliente", "week_of_year": "Settimana", "machine_name": "Machine",
           "total_peso": "Sum of Peso", "batch_count": "Batches"}


class SettimanaTab(ttk.Frame):
    """Embeddable 'Situazione Settimana' tab."""

    def __init__(self, master, on_shared_cache_changed: Callable[[], None] | None = None):
        super().__init__(master)
        self._on_shared_cache_changed = on_shared_cache_changed
        self.loaded_frames = {}          # "dfm" / "data_prod" -> DataFrame
        self._shared_dfm_path = ""
        self._shared_prod_path = ""
        # A path that was tried once is not retried on its own (see sync_shared_async).
        self._shared_dfm_attempted = ""
        self._shared_prod_attempted = ""
        self.batch_weights = pd.DataFrame()
        self._shared_syncing = False
        self._weekly_calculating = False

        self._build_upload_panel()
        self._build_toolbar()
        self._build_treeview()
        self._refresh_source_labels_from_cache()
        # Load shared data when the user opens this page, rather than
        # competing with the main Situation restore during startup.

    def on_shown(self) -> None:
        """Load shared weekly sources when this page is opened."""
        self.after_idle(self.sync_shared_async)

    # ------------------------------------------------------------------ UI
    def _build_upload_panel(self):
        panel = ttk.LabelFrame(self, text="1) Upload files (shared with the Situazione tab)")
        panel.pack(side="top", fill="x", padx=8, pady=6)

        self.source_rows = {}
        for key, label in SOURCE_LABELS.items():
            row = SourceRow(panel, key, label, self._handle_upload)
            row.pack(fill="x", padx=4, pady=2)
            self.source_rows[key] = row

    def _build_toolbar(self):
        """Build the toolbar: Calculate, Export to Excel and the week selector."""
        bar = ttk.Frame(self)
        bar.pack(side="top", fill="x", padx=8, pady=4)

        self.refresh_btn = ttk.Button(bar, text="2) Calculate", command=self._on_refresh)
        self.refresh_btn.pack(side="left", padx=4)

        self.export_btn = ttk.Button(bar, text="📤 Export to Excel", command=self._on_export)
        self.export_btn.pack(side="left", padx=4)

        ttk.Label(bar, text="Week:").pack(side="left", padx=(16, 4))
        self.week_var = tk.StringVar(value="All")
        self.week_combo = ttk.Combobox(bar, textvariable=self.week_var, state="readonly",
                                        width=10, values=["All"])
        self.week_combo.pack(side="left")
        self.week_combo.bind("<<ComboboxSelected>>", lambda _e: self._render())

        self.summary_lbl = ttk.Label(bar, text="")
        self.summary_lbl.pack(side="right", padx=8)

    def _build_treeview(self):
        frame = ttk.Frame(self)
        frame.pack(side="top", fill="both", expand=True, padx=8, pady=6)

        self.tree = ttk.Treeview(frame, columns=COLUMNS, show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="")
        self.tree.column("#0", width=10, stretch=False)
        for c in COLUMNS:
            self.tree.heading(c, text=HEADERS[c])
            anchor = "w" if c in ("cliente", "machine_name") else "center"
            self.tree.column(c, width=140, anchor=anchor)

        vsb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        self.tree.tag_configure("customer", background="#dbeafe", font=("Segoe UI", 9, "bold"))
        self.tree.tag_configure("week", background="#eef2f7", font=("Segoe UI", 9, "bold"))
        self.tree.tag_configure("grand_total", background="#16324f", foreground="#ffffff",
                                 font=("Segoe UI", 9, "bold"))

    # ------------------------------------------------------------- uploads
    def _handle_upload(self, key, path):
        """Load weekly DFM/Produzione in a worker; keep Tk updates on main thread."""
        if not hasattr(self, "_uploading_sources"):
            self._uploading_sources = set()
        if key in self._uploading_sources:
            return
        self._uploading_sources.add(key)
        self.source_rows[key].set_status(True, "⏳ Importing…")
        loader_fn = data_loaders.load_produzione if key == "data_prod" else data_loaders.load_dfm

        def worker():
            source_path = str(path)
            produzione_folder_path = source_path if key == "data_prod" and Path(source_path).is_dir() else None
            merged_frame = None
            try:
                if key == "data_prod" and Path(source_path).is_dir():
                    from parsers.produzione_folder import merge_produzione_folder
                    source_path, merged_frame, merge_summary = merge_produzione_folder(source_path)
                    source_path = str(source_path)   # SQLite cannot store a Path: the upload failed half way
                    logger.info(
                        "Weekly tab merged PRODUZIONE folder: %s file(s), %s sheet(s), %s expanded row(s)",
                        merge_summary["files"], merge_summary["sheets"], merge_summary["rows"],
                    )
                df, errors = loader_fn(source_path)
                if errors or df is None or df.empty:
                    raise ValueError("; ".join(errors) if errors else "The file is empty after filtering")
                if merged_frame is not None:
                    import utility.situazione_db as db
                    db.save_frame_cache("produzione_merged", merged_frame, source_path=source_path)
                    # The shared "data_prod" snapshot has its own layout (partita, end_prod) that
                    # Situazione and Overview read; this page's weekly frame must never replace it.
                    shared, shared_errors = data_loaders.load_data_prod(source_path)
                    if shared_errors or shared is None or shared.empty:
                        logger.warning("Shared production data not updated from the folder: %s",
                                       "; ".join(shared_errors) or "no rows")
                    else:
                        db.save_frame_cache("data_prod", shared, source_path=source_path)
                        db.save_upload(
                            "data_prod", Path(source_path).name, len(shared), "ok",
                            f"✅ {len(shared)} rows - {Path(source_path).name}", file_path=source_path,
                        )
                        save_source("data_prod", source_path)
                error = None
            except Exception as exc:  # noqa: BLE001
                df, error = None, exc

            def apply_result():
                self._uploading_sources.discard(key)
                if error is not None:
                    self.source_rows[key].set_status(False, f"❌ {error}")
                    self.loaded_frames.pop(key, None)
                    return
                self.loaded_frames[key] = df
                self.source_rows[key].set_status(True, f"✅ {len(df)} rows")
                logger.info("Situazione Settimana: %s uploaded — %d rows (%s)", key, len(df), os.path.basename(source_path))
                if key == "dfm":
                    threading.Thread(target=self._save_shared_dfm, args=(source_path,), daemon=True,
                                     name="planning-weekly-dfm-index").start()
                elif key == "data_prod":
                    threading.Thread(target=self._save_shared_prod,
                                     args=(source_path, produzione_folder_path), daemon=True,
                                     name="planning-weekly-prod-cache").start()
                self._auto_calculate_if_ready()

            post_to_ui(self, apply_result)
        threading.Thread(target=worker, daemon=True, name=f"planning-weekly-upload-{key}").start()

    # ---------------------------------------------------- shared DFM / Prod
    def _refresh_source_labels_from_cache(self):
        """Immediately display remembered file names on startup before async load."""
        dfm_cache = load_dfm_cache()
        dfm_path = str(dfm_cache.get("source_path") or "")
        if dfm_path and Path(dfm_path).is_file():
            self.source_rows["dfm"].set_status(True, f"● {Path(dfm_path).name}")

        prod_cache = load_prod_cache()
        prod_path = prod_cache.get("source_path") or str(source_path("data_prod", existing_only=True) or "")
        if prod_path and Path(prod_path).is_file():
            self.source_rows["data_prod"].set_status(True, f"● {Path(prod_path).name}")

    def sync_shared_dfm(self):
        """Load the DFM selected in either page from the shared persistent cache."""
        cache = load_dfm_cache()
        dfm_path = str(cache.get("source_path") or "")
        source_path_obj = Path(str(dfm_path))
        if not source_path_obj.is_file() or self._shared_dfm_path == str(source_path_obj):
            return
        try:
            df, errors = data_loaders.load_dfm(str(source_path_obj))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not restore shared DFM file: %s", exc, exc_info=True)
            return
        if errors or df is None or df.empty:
            return
        self.loaded_frames["dfm"] = df
        self._shared_dfm_path = str(source_path_obj)
        self.source_rows["dfm"].set_status(True, f"✅ {len(df)} rows")

    def sync_shared_async(self):
        """Restore shared DFM/Produzione in a worker so startup stays responsive."""
        if self._shared_syncing:
            return
        dfm_cache = load_dfm_cache()
        dfm_path = str(dfm_cache.get("source_path") or "")
        prod_cache = load_prod_cache()
        prod_path = str(prod_cache.get("source_path") or source_path("data_prod", existing_only=True) or "")
        # A file that failed to load (or loaded empty) never becomes "synced", so without the
        # "attempted" memory every pass found it still missing and started another worker
        # reading the same big workbook -- endlessly, which froze the app.
        needs_dfm = bool(dfm_path and os.path.isfile(dfm_path)
                         and self._shared_dfm_path != dfm_path and self._shared_dfm_attempted != dfm_path)
        needs_prod = bool(prod_path and os.path.isfile(prod_path)
                          and self._shared_prod_path != prod_path and self._shared_prod_attempted != prod_path)
        if not (needs_dfm or needs_prod):
            return

        self._shared_syncing = True
        if needs_dfm:
            self._shared_dfm_attempted = dfm_path
        if needs_prod:
            self._shared_prod_attempted = prod_path

        def worker():
            dfm_result = None
            prod_result = None
            if needs_dfm:
                try:
                    dfm_result = data_loaders.load_dfm(dfm_path)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Could not restore shared DFM file: %s", exc, exc_info=True)
            if needs_prod:
                try:
                    prod_result = data_loaders.load_produzione(prod_path)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Could not restore shared Produzione file: %s", exc, exc_info=True)

            def apply_result():
                self._shared_syncing = False
                if dfm_result and not dfm_result[1] and dfm_result[0] is not None and not dfm_result[0].empty:
                    df = dfm_result[0]
                    self.loaded_frames["dfm"] = df
                    self._shared_dfm_path = dfm_path
                    self.source_rows["dfm"].set_status(True, f"✅ {len(df)} rows")
                if prod_result and not prod_result[1] and prod_result[0] is not None and not prod_result[0].empty:
                    df = prod_result[0]
                    self.loaded_frames["data_prod"] = df
                    self._shared_prod_path = prod_path
                    self.source_rows["data_prod"].set_status(True, f"✅ {len(df)} rows")
                self._auto_calculate_if_ready()

            post_to_ui(self, apply_result)

        threading.Thread(target=worker, daemon=True).start()

    def _save_shared_dfm(self, path):
        try:
            counts = save_dfm_workbook(Path(path), Path(path).name)
            self._shared_dfm_path = str(Path(path))
            if self._on_shared_cache_changed:
                self._on_shared_cache_changed()
            logger.info("DFM imported into SQLite: %s", counts)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not update shared DFM reference: %s", exc, exc_info=True)
            # The import is all-or-nothing: record an error upload (never ok) and show it on the DFM row.
            msg = f"DFM import failed: {exc}"
            try:
                from utility import situazione_db as _db
                _db.save_upload("dfm", Path(path).name, 0, "error", msg, file_path=str(path))
            except Exception as _ignored:  # noqa: BLE001
                logger.debug("situazione_settimana_tab._save_shared_dfm: ignored %r", _ignored)
            row = self.source_rows.get("dfm")
            if row is not None:
                post_to_ui(self, lambda: row.set_status(False, f"❌ {msg}") if row.winfo_exists() else None)

    def sync_shared_prod(self):
        """Load the Produzione file selected in either page from the shared cache."""
        cache = load_prod_cache()
        prod_path = cache.get("source_path") or str(source_path("data_prod", existing_only=True) or "")
        source_path_obj = Path(str(prod_path))
        if not source_path_obj.is_file() or self._shared_prod_path == str(source_path_obj):
            return
        try:
            df, errors = data_loaders.load_produzione(str(source_path_obj))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not restore shared Produzione file: %s", exc, exc_info=True)
            return
        if errors or df is None or df.empty:
            return
        self.loaded_frames["data_prod"] = df
        self._shared_prod_path = str(source_path_obj)
        self.source_rows["data_prod"].set_status(True, f"✅ {len(df)} rows")

    def _save_shared_prod(self, path, source_folder=None):
        try:
            save_prod_cache(Path(path), source_folder=source_folder)
            from calculate.analysis import production_store
            production_store.refresh_from_file(path)      # the Data Analysis copy of the figures (never raises)
            save_source("data_prod", path)
            save_source("produzione", path)
            self._shared_prod_path = str(Path(path))
            if self._on_shared_cache_changed:
                post_to_ui(self, self._on_shared_cache_changed)   # this runs on a worker thread
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not update shared Produzione reference: %s", exc, exc_info=True)

    def _auto_calculate_if_ready(self):
        """Recalculate automatically without blocking startup or the UI."""
        if "dfm" in self.loaded_frames and "data_prod" in self.loaded_frames:
            self._on_refresh_async()

    def _on_refresh_async(self):
        """Calculate the weekly batch weights from the DFM and production data on a
        worker thread (a second request is ignored while one runs) and render the
        result when it is ready.
        """
        if self._weekly_calculating:
            return

        dfm_df = self.loaded_frames.get("dfm")
        prod_df = self.loaded_frames.get("data_prod")
        if dfm_df is None or prod_df is None:
            return

        dfm_snapshot = dfm_df.copy()
        prod_snapshot = prod_df.copy()
        self._weekly_calculating = True
        self.summary_lbl.config(text="Calculating in background…")

        def worker():
            try:
                result = logic.compute_batch_weights(prod_snapshot, dfm_snapshot)
                error = None
            except Exception as exc:  # noqa: BLE001
                result = pd.DataFrame()
                error = exc

            def apply_result():
                self._weekly_calculating = False
                if error:
                    logger.error("Situazione Settimana: background calculation failed: %s", error)
                    self.summary_lbl.config(text="Calculation failed")
                    return
                if not self.winfo_exists():
                    return
                self.batch_weights = result
                weeks = logic.available_weeks(self.batch_weights)
                self.week_combo["values"] = ["All"] + [str(w) for w in weeks]
                if self.week_var.get() not in self.week_combo["values"]:
                    self.week_var.set("All")
                logger.info(
                    "Situazione Settimana: calculated — %d batches across %d week(s)",
                    len(self.batch_weights), len(weeks),
                )
                self._render()

            post_to_ui(self, apply_result)

        threading.Thread(target=worker, daemon=True).start()

    # -------------------------------------------------------------- refresh
    def _on_refresh(self):
        dfm_df = self.loaded_frames.get("dfm")
        prod_df = self.loaded_frames.get("data_prod")
        if prod_df is None or dfm_df is None:
            messagebox.showwarning(
                "Missing data",
                "Upload both the Produzione file and the DFM file before calculating "
                "(either here or on the Situazione tab — they're shared)."
            )
            return

        self.batch_weights = logic.compute_batch_weights(prod_df, dfm_df)
        weeks = logic.available_weeks(self.batch_weights)
        self.week_combo["values"] = ["All"] + [str(w) for w in weeks]
        if self.week_var.get() not in self.week_combo["values"]:
            self.week_var.set("All")
        logger.info("Situazione Settimana: calculated — %d batches across %d week(s)",
                    len(self.batch_weights), len(weeks))
        self._render()

    # -------------------------------------------------------------- display
    def _render(self):
        """Fill the weekly table: for the selected week, one group per customer with its
        batch count and total weight, plus the grand totals shown in the summary label.
        """
        self.tree.delete(*self.tree.get_children())
        if self.batch_weights.empty:
            self.summary_lbl.config(text="")
            return

        week_filter = self.week_var.get()
        summary = logic.summarize(self.batch_weights, week_of_year=week_filter)
        if summary.empty:
            self.summary_lbl.config(text="No batches for this week")
            return

        grand_peso = 0.0
        grand_batches = 0
        for cliente, cust_group in summary.groupby("cliente"):
            cust_peso = cust_group["total_peso"].sum()
            cust_batches = int(cust_group["batch_count"].sum())
            grand_peso += cust_peso
            grand_batches += cust_batches
            cust_node = self.tree.insert(
                "", "end", text="",
                values=(cliente, "", "", f"{cust_peso:g}", cust_batches),
                tags=("customer",), open=True,
            )
            for week, week_group in cust_group.groupby("week_of_year"):
                week_peso = week_group["total_peso"].sum()
                week_batches = int(week_group["batch_count"].sum())
                week_node = self.tree.insert(
                    cust_node, "end", text="",
                    values=("", int(week), "", f"{week_peso:g}", week_batches),
                    tags=("week",), open=True,
                )
                for _, r in week_group.sort_values("machine_name").iterrows():
                    self.tree.insert(
                        week_node, "end", text="",
                        values=("", "", r["machine_name"], f"{r['total_peso']:g}", int(r["batch_count"])),
                    )

        self.tree.insert(
            "", "end", text="",
            values=("Grand Total", "", "", f"{grand_peso:g}", grand_batches),
            tags=("grand_total",),
        )
        week_label = "all weeks" if week_filter == "All" else f"week {week_filter}"
        self.summary_lbl.config(text=f"{grand_batches} batches, {grand_peso:g} kg total ({week_label})")

    # -------------------------------------------------------------- export
    def _on_export(self):
        """Export the weekly summary to a styled Excel file chosen by the user (the
        selected week, the date ranges of the weeks and the per-customer totals).
        """
        if self.batch_weights.empty:
            messagebox.showinfo("No data", "Calculate before exporting.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".xlsx",
                                             filetypes=[("Excel", "*.xlsx")],
                                             initialfile="Situazione_Settimanale.xlsx")
        if not path:
            return

        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from openpyxl.utils import get_column_letter

        week_filter = self.week_var.get()
        summary = logic.summarize(self.batch_weights, week_of_year=week_filter)
        week_ranges = logic.week_date_ranges(self.batch_weights)

        thin = Side(style="thin", color="B0B0B0")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        center = Alignment(horizontal="center", vertical="center")
        header_fill = PatternFill(start_color="16324F", end_color="16324F", fill_type="solid")
        customer_fills = [PatternFill(start_color=c, end_color=c, fill_type="solid")
                           for c in ("FFFFFF", "F4F6F8")]

        wb = Workbook()
        ws = wb.active
        ws.title = "Situazione Settimana"

        # Flat table: one row per Cliente/Settimana/Machine, every cell filled in --
        # this is what lets Settimana (and every other column) get its own
        # working Excel filter dropdown, unlike a subtotal/outline layout.
        headers = [HEADERS[c] for c in COLUMNS]
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True, name="Arial", color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = center
            cell.border = border

        summary = summary.sort_values(["cliente", "week_of_year", "machine_name"])
        clientes_seen = []
        # Styling via `for cell in ws[ws.max_row]:` after every append() is
        # quadratic in row count -- `ws[n]` recomputes max_column by
        # rescanning every cell written so far. Tracking the row number by
        # hand and writing via ws.cell(...) instead keeps this linear (same
        # fix, same reasoning, as gui/tabs/prezzi_tab.py's own export).
        row_num = 1
        for _, r in summary.iterrows():
            if r["cliente"] not in clientes_seen:
                clientes_seen.append(r["cliente"])
            shade = customer_fills[clientes_seen.index(r["cliente"]) % 2]
            row_num += 1
            values = [r["cliente"], int(r["week_of_year"]), r["machine_name"], r["total_peso"], int(r["batch_count"])]
            for col_num, value in enumerate(values, start=1):
                cell = ws.cell(row=row_num, column=col_num, value=value)
                cell.fill = shade
                cell.font = Font(name="Arial")
                cell.alignment = center
                cell.border = border

        last_row = ws.max_row
        last_col_letter = get_column_letter(len(COLUMNS))
        if last_row > 1:
            ws.auto_filter.ref = f"A1:{last_col_letter}{last_row}"
        ws.freeze_panes = "A2"
        for i, c in enumerate(COLUMNS, start=1):
            ws.column_dimensions[get_column_letter(i)].width = 16

        # Week -> date range reference table, off to the side
        ref_col = len(COLUMNS) + 2  # leave one blank column as a gap
        ref_col_letter = get_column_letter(ref_col)
        ws.cell(row=1, column=ref_col, value="Settimana").font = Font(bold=True, name="Arial", color="FFFFFF")
        ws.cell(row=1, column=ref_col + 1, value="From").font = Font(bold=True, name="Arial", color="FFFFFF")
        ws.cell(row=1, column=ref_col + 2, value="To").font = Font(bold=True, name="Arial", color="FFFFFF")
        for c in range(ref_col, ref_col + 3):
            cell = ws.cell(row=1, column=c)
            cell.fill = header_fill
            cell.alignment = center
            cell.border = border
        for i, (week, (start, end)) in enumerate(week_ranges.items(), start=2):
            ws.cell(row=i, column=ref_col, value=int(week))
            ws.cell(row=i, column=ref_col + 1, value=start)
            ws.cell(row=i, column=ref_col + 2, value=end)
            for c in range(ref_col, ref_col + 3):
                cell = ws.cell(row=i, column=c)
                cell.alignment = center
                cell.border = border
                cell.font = Font(name="Arial")
                if c > ref_col:
                    cell.number_format = "dd/mm/yyyy"
        ws.column_dimensions[ref_col_letter].width = 12
        ws.column_dimensions[get_column_letter(ref_col + 1)].width = 12
        ws.column_dimensions[get_column_letter(ref_col + 2)].width = 12

        safe_save_workbook(wb, path)
        logger.info("Situazione Settimana: exported to %s", path)
        messagebox.showinfo("Completed", f"Export completed successfully:\n{path}")
