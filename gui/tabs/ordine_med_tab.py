"""ui/tabs/ordine_med_tab.py — "Ordine Med" tab: same layout/button naming
as Ordine Kamal (Input / Raw Yarn Matching / ▶ Convert), reading the raw
ORDINE export and producing 'Ordine da creare' + Filato X Tinturia. See
ordine_med.py for the full reverse-engineering notes.
"""

from __future__ import annotations

from utility import auth
import threading
from exporters.master_formats import FILATO_FILE_NAME
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

# ordine_med.py's real work (Excel parsing/export) pulls in pandas +
# openpyxl transitively -- deferred to first real use (Convert click)
# rather than paid at tab-construction time. See utility.utils.LazyModule
# and the matching note in gui/tabs/kamal_tab.py for the full reasoning;
# this tab showed up as its own ~0.16s block in the same startup profile.
from utility.utils import LazyModule
ordine_med = LazyModule("pipelines.ordine_med")

from utility.densita_cache import load_densita_cache, save_densita_cache
from utility.magazino_cache import load_magazino_cache, save_magazino_cache
from utility.ui_thread import post_to_ui
from utility.utils import logger
from gui.numbered_frames import numbered_label_frame


# Page section rows; update these numbers to reorder the sections.
_MED_ROW_INPUT = 0
_MED_ROW_SHARED_INFO = 1
_MED_ROW_RAW_YARN = 2
_MED_ROW_BAGNO = 3
_MED_ROW_ERP_FILES = 4
_MED_ROW_ACTION = 5


class OrdineMedTab(ttk.Frame):
    """The "Ordine Med" page: reads the MED order file and creates the Ordine MED
    workbook (orders to create, system-import sheet, filato availability) using
    Articoli, DFM, Listini, Magazino and LOTTO; machine delivery scheduling follows Overview.
    """
    def __init__(self, parent, situazione_tab=None, prefs: dict | None = None, save_prefs=None, logger=None, on_shared_cache_changed=None, on_notification=None, source_bar_factory=None, machine_totals_provider=None):
        """Create the Ordine Med page: keep the preferences and callbacks, the file/folder state, then build the widgets and restore the saved paths."""
        super().__init__(parent)
        self._situazione_tab = situazione_tab
        self._prefs = prefs or {}
        self._save_prefs = save_prefs or (lambda **_kw: None)
        self._logger = logger
        self._on_shared_cache_changed = on_shared_cache_changed
        self._on_notification = on_notification
        self._source_bar_factory = source_bar_factory
        self._machine_totals_provider = machine_totals_provider
        self._machine_totals_snapshot: dict[int, int] | None = None
        self.ordine_path: Path | None = None
        self.output_path: Path | None = None
        self.erp_folder: Path | None = None
        self.filato_folder: Path | None = None
        self.erp_enabled = tk.BooleanVar(value=True)
        self.filato_enabled = tk.BooleanVar(value=True)
        self.bagno_enabled = tk.BooleanVar(value=False)
        self.bagno_start_var = tk.StringVar(value="")
        self.magazino_path: Path | None = None
        self.densita_path: Path | None = None
        self._build_ui()
        self._restore_saved_paths()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        """Build the page: Ordine file and output-folder pickers, the shared-data status
        line, the bagno options and the Convert button with its status label.
        """
        self.columnconfigure(0, weight=1)

        sel_frame = numbered_label_frame(self, 1, "Input")
        sel_frame.grid(row=_MED_ROW_INPUT, column=0, sticky="ew", padx=4, pady=(4, 2))
        sel_frame.columnconfigure((0, 1), weight=1)
        ttk.Button(sel_frame, text="📄 Select Ordine File", command=self._on_select_ordine, width=18).grid(row=0, column=0, padx=4, pady=4, sticky="ew")
        ttk.Button(sel_frame, text="💾 Output Folder", command=self._on_select_output, width=16).grid(row=0, column=1, padx=4, pady=4, sticky="ew")
        self._lbl_ordine = ttk.Label(sel_frame, text="No Ordine file selected", foreground="grey", anchor="w")
        self._lbl_ordine.grid(row=1, column=0, sticky="ew", padx=4)
        self._lbl_output = ttk.Label(sel_frame, text="No output folder selected", foreground="grey", anchor="w")
        self._lbl_output.grid(row=1, column=1, sticky="ew", padx=4)

        self._lbl_shared = ttk.Label(
            self,
            text="Articoli (Titolo) and Listini (Prezzo): shared automatically with whatever was last uploaded elsewhere.",
            foreground="grey", anchor="w", wraplength=720, justify="left",
        )
        self._lbl_shared.grid(row=_MED_ROW_SHARED_INFO, column=0, sticky="ew", padx=4, pady=(2, 0))
        self._lbl_shared.grid_remove()

        yarn_frame = numbered_label_frame(self, 2, "Raw Yarn Matching")
        yarn_frame.grid(row=_MED_ROW_RAW_YARN, column=0, sticky="ew", padx=4, pady=(4, 2))
        yarn_frame.columnconfigure(1, weight=1)
        ttk.Button(yarn_frame, text="📦 Select Magazino File…", command=self._on_select_magazino, width=20).grid(row=0, column=0, padx=4, pady=3, sticky="w")
        self._lbl_magazino = ttk.Label(yarn_frame, text="No Magazino file selected", foreground="grey", anchor="w")
        self._lbl_magazino.grid(row=0, column=1, sticky="ew", padx=4)
        ttk.Button(yarn_frame, text="📦 Select Densita Query", command=self._on_select_densita, width=20).grid(row=1, column=0, padx=4, pady=3, sticky="w")
        self._lbl_densita = ttk.Label(yarn_frame, text="No Densita Query file selected", foreground="grey", anchor="w")
        self._lbl_densita.grid(row=1, column=1, sticky="ew", padx=4)
        # Shared input files are uploaded from the source bar at the top. This
        # legacy panel is hidden when that bar is available.
        if self._source_bar_factory is not None:
            yarn_frame.grid_remove()

        bagno_frame = numbered_label_frame(self, 3, "Bagno Preposato (MED)")
        bagno_frame.grid(row=_MED_ROW_BAGNO, column=0, sticky="ew", padx=4, pady=(3, 2))
        bagno_frame.columnconfigure(2, weight=1)
        ttk.Label(bagno_frame, text="First bagno:").grid(row=0, column=0, padx=(0, 5), pady=2, sticky="w")
        ttk.Entry(bagno_frame, textvariable=self.bagno_start_var, width=14).grid(row=0, column=1, padx=4, pady=2, sticky="w")
        ttk.Checkbutton(
            bagno_frame, text="Use bagno sequence", variable=self.bagno_enabled,
        ).grid(row=0, column=2, padx=8, pady=2, sticky="w")
        ttk.Label(
            bagno_frame,
            text="Default: disabled. Example: T1200. Only repeated colour/machine/ABBIN groups keep the bath on split rows.",
            foreground="grey",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 0))

        erp_frame = numbered_label_frame(self, 4, "Also Extract ERP Files")
        erp_frame.grid(row=_MED_ROW_ERP_FILES, column=0, sticky="ew", padx=4, pady=(3, 2))
        erp_frame.columnconfigure(1, weight=1)
        ttk.Button(
            erp_frame, text="📁 Select ERP Files Folder…", command=self._on_select_erp_folder, width=22
        ).grid(row=0, column=0, padx=(0, 6), pady=(2, 4), sticky="w")
        ttk.Checkbutton(
            erp_frame, text="Extract ERP order file (Ordine_MED_ERP.xlsx)", variable=self.erp_enabled
        ).grid(row=0, column=1, sticky="w", pady=(2, 4))
        self._lbl_erp = ttk.Label(erp_frame, text="No folder selected", foreground="grey", anchor="w")
        self._lbl_erp.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        ttk.Button(
            erp_frame, text="📁 Select Filato Folder…", command=self._on_select_filato_folder, width=22
        ).grid(row=2, column=0, padx=(0, 6), pady=(4, 2), sticky="w")
        ttk.Checkbutton(
            erp_frame, text="Extract Filato X Tinturia.xlsx", variable=self.filato_enabled
        ).grid(row=2, column=1, sticky="w", pady=(4, 2))
        self._lbl_filato = ttk.Label(erp_frame, text="No folder selected", foreground="grey", anchor="w")
        self._lbl_filato.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 2))
        self.erp_enabled.trace_add("write", lambda *_: self._save_prefs(ordine_med_erp_enabled=self.erp_enabled.get()))
        self.filato_enabled.trace_add("write", lambda *_: self._save_prefs(ordine_med_filato_enabled=self.filato_enabled.get()))
        self.bagno_enabled.trace_add("write", lambda *_: self._save_prefs(ordine_med_bagno_enabled=self.bagno_enabled.get()))
        self.bagno_start_var.trace_add("write", lambda *_: self._save_prefs(ordine_med_bagno_start=self.bagno_start_var.get()))

        action_frame = ttk.Frame(self, padding=(6, 4))
        action_frame.grid(row=_MED_ROW_ACTION, column=0, sticky="ew", padx=4, pady=2)
        if self._source_bar_factory is not None:
            from gui.source_bar import attach_after
            attach_after(self, self._source_bar_factory(self, "ordine_med"), sel_frame)
        self._btn_convert = ttk.Button(
            action_frame, text="▶  Convert", command=self._on_convert, style="Accent.TButton"
        )
        self._btn_convert.pack(side="left")
        from gui.column_picker import columns_button
        columns_button(action_frame, "ordine_med").pack(side="left", padx=(8, 0))
        self._lbl_status = ttk.Label(action_frame, text="", foreground="grey")
        self._lbl_status.pack(side="left", padx=12)

    # --------------------------------------------------------------- events
    def _on_select_ordine(self):
        path = filedialog.askopenfilename(filetypes=[("Excel files", "*.xlsx;*.xlsm"), ("All files", "*.*")])
        if not path:
            return
        self.ordine_path = Path(path)
        self._lbl_ordine.config(text=str(self.ordine_path), foreground="black")
        self._save_prefs(ordine_med_data_path=str(self.ordine_path))

    def _on_select_output(self):
        path = filedialog.askdirectory(title="Select Ordine MED output folder")
        if not path:
            return
        self.output_path = Path(path)
        self._lbl_output.config(text=str(self.output_path), foreground="black")
        self._save_prefs(ordine_med_output_dir=str(self.output_path))

    def _on_select_erp_folder(self):
        path = filedialog.askdirectory(title="Select ERP file folder")
        if not path:
            return
        self.erp_folder = Path(path)
        self._lbl_erp.config(text=str(self.erp_folder), foreground="black")
        self._save_prefs(ordine_med_erp_folder=str(self.erp_folder))

    def _on_select_filato_folder(self):
        path = filedialog.askdirectory(title="Select Filato X Tinturia output folder")
        if not path:
            return
        self.filato_folder = Path(path)
        self._lbl_filato.config(text=str(self.filato_folder), foreground="black")
        self._save_prefs(ordine_med_filato_folder=str(self.filato_folder))

    @auth.requires("can_import_data")
    def _on_select_magazino(self):
        path = filedialog.askopenfilename(filetypes=[("Excel files", "*.xlsx;*.xls")])
        if not path:
            return
        self.magazino_path = Path(path)
        self._lbl_magazino.config(text=str(self.magazino_path), foreground="black")
        # Shared with Ordine Elvy / Ordine Kamal / Situazione Generale /
        # Magazino Filato -- same cache, same key, read by all of them.
        save_magazino_cache(path)
        if self._on_shared_cache_changed:
            self._on_shared_cache_changed()

    @auth.requires("can_import_data")
    def _on_select_densita(self):
        """Pick the density workbook, remember it and save its data as the shared density source."""
        path = filedialog.askopenfilename(filetypes=[("Excel files", "*.xlsx;*.xlsm"), ("All files", "*.*")])
        if not path:
            return
        self.densita_path = Path(path)
        self._lbl_densita.config(text=str(self.densita_path), foreground="black")
        save_densita_cache(path)
        try:
            from exporters.biglietti_exporter import load_densita_query
            from utility.source_manager import save as save_source_frame
            import pandas as pd
            density_map, _ = load_densita_query(Path(path))
            rows = [{"partita": partita, **values} for partita, values in density_map.items()]
            if rows:
                save_source_frame("densita_lookup", pd.DataFrame(rows), path)
        except Exception as _ignored:
            logger.debug("gui.tabs.ordine_med_tab._on_select_densita: ignored %r", _ignored)
        if self._on_shared_cache_changed:
            self._on_shared_cache_changed()

    def _restore_saved_paths(self):
        """Restore the saved output folder, ERP folder and other paths that still exist, and show them in the labels."""
        output_str = self._prefs.get("ordine_med_output_dir") or self._prefs.get("ordine_med_output_path")
        if output_str:
            candidate = Path(output_str)
            if candidate.is_dir() or self._prefs.get("ordine_med_output_path"):
                self.output_path = candidate if candidate.is_dir() else candidate.parent
                self._lbl_output.config(text=str(self.output_path), foreground="black")
        erp_str = self._prefs.get("ordine_med_erp_folder")
        if erp_str and Path(erp_str).is_dir():
            self.erp_folder = Path(erp_str)
            self._lbl_erp.config(text=erp_str, foreground="black")
        filato_str = self._prefs.get("ordine_med_filato_folder")
        if filato_str and Path(filato_str).is_dir():
            self.filato_folder = Path(filato_str)
            self._lbl_filato.config(text=filato_str, foreground="black")
        self.erp_enabled.set(bool(self._prefs.get("ordine_med_erp_enabled", True)))
        self.filato_enabled.set(bool(self._prefs.get("ordine_med_filato_enabled", True)))
        self.bagno_enabled.set(bool(self._prefs.get("ordine_med_bagno_enabled", False)))
        self.bagno_start_var.set(str(self._prefs.get("ordine_med_bagno_start", "")))

        ordine = self._prefs.get("ordine_med_data_path")
        if ordine and Path(ordine).is_file():
            self.ordine_path = Path(ordine)
            self._lbl_ordine.config(text=str(ordine), foreground="black")

        cache = load_magazino_cache()
        if cache.get("source_path"):
            self.magazino_path = Path(cache["source_path"])
            self._lbl_magazino.config(text=f"✅ Shared: {cache['source_path']}", foreground="black")

        cache = load_densita_cache()
        if cache.get("source_path") and Path(cache["source_path"]).is_file():
            self.densita_path = Path(cache["source_path"])
            self._lbl_densita.config(text=cache["source_path"], foreground="black")

    def sync_shared_magazino(self):
        """Public hook (same shape as Kamal's) so switching to this tab
        after a Magazino upload elsewhere reflects it without re-browsing."""
        cache = load_magazino_cache()
        if cache.get("source_path"):
            self.magazino_path = Path(cache["source_path"])
            self._lbl_magazino.config(text=f"✅ Shared: {cache['source_path']}", foreground="black")

    def sync_shared_densita(self):
        """Reflect a Densita' Query file chosen on any other page."""
        cache = load_densita_cache()
        source = cache.get("source_path")
        if source and Path(source).is_file():
            self.densita_path = Path(source)
            self._lbl_densita.config(text=source, foreground="black")

    def _set_status(self, msg: str):
        color = "#b00020" if msg.startswith("Error") else ("grey" if "..." in msg else "green")
        post_to_ui(self, lambda: self._lbl_status.config(text=msg, foreground=color))

    def _reset_bagno_controls(self):
        """Clear one-shot MED sequencing input after a conversion attempt."""
        self.bagno_start_var.set("")
        self.bagno_enabled.set(False)

    def _on_convert(self):
        if not self.ordine_path or not self.ordine_path.is_file():
            return messagebox.showwarning("Missing input", "Select an Ordine file.")
        if not self.output_path or not self.output_path.is_dir():
            return self._on_select_output() or messagebox.showwarning("Missing output", "Select an output folder.")
        from exporters.input_check import check_med_input
        problems = check_med_input(self.ordine_path)
        if problems and not messagebox.askyesno(
            "Check the Ordine file",
            "The file looks incomplete:\n\n" + "\n".join(f"• {p}" for p in problems)
            + "\n\nConvert anyway?", icon="warning",
        ):
            return
        if self._machine_totals_provider is not None:
            try:
                self._machine_totals_snapshot = self._machine_totals_provider()
            except Exception as exc:
                if self._logger:
                    self._logger.exception("Could not read the Overview machine schedule")
                return messagebox.showerror("Machine schedule", str(exc))
        # Snapshot Tk variables before entering the worker; Tkinter variables
        # must not be read from a background thread.
        self._bagno_enabled_snapshot = bool(self.bagno_enabled.get())
        self._bagno_start_snapshot = self.bagno_start_var.get().strip()
        self._erp_enabled_snapshot = bool(self.erp_enabled.get())
        self._filato_enabled_snapshot = bool(self.filato_enabled.get())
        # The columns the planner switched off in the column picker (also a UI-thread read).
        from utility.column_selection import load_hidden
        self._hidden_columns_snapshot = load_hidden("ordine_med")
        self._btn_convert.config(state="disabled")
        self._set_status("Converting...")
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        """The Ordine MED conversion (worker thread): load the order, compute MC and
        group, optional bagno, Titolo, Cliente, Commento and Prezzo, check the filato
        availability and write Ordine_MED.xlsx and Prezzi Ordine Med <n>.xlsx (plus the optional ERP and
        filato files); the result is reported through post_to_ui().
        """
        try:
            from exporters.biglietti_exporter import (
                load_articoli_marca_lookup,
                load_articoli_titolo_map,
                load_densita_query,
                load_prezzo_lookup,
            )
            records = ordine_med.load_ordine(self.ordine_path)
            ordine_med.compute_mc_and_gruppo(records)
            if getattr(self, "_bagno_enabled_snapshot", False):
                ordine_med.assign_bagno_prepostato(records, self._bagno_start_snapshot)

            codes_map = load_articoli_marca_lookup() or load_articoli_titolo_map()
            ordine_med.compute_titolo(records, codes_map)
            ordine_med.compute_cliente(records)
            ordine_med.compute_commento(records)

            price_lookup, _src = load_prezzo_lookup()
            ordine_med.compute_prezzo(records, price_lookup)
            ordine_med.compute_prezzo_plus2(records)

            dfm_pairs = set()
            try:
                # DFM is persisted as a normalized SQLite snapshot. The raw workbook
                # is not required after upload or after an application restart.
                # Every Articolo/Colore pair of the saved DFM, all customer prefixes, from
                # SQLite -- so "Check Articolo" works after a restart without the workbook.
                from parsers.dfm_lookup import load_dfm_pairs
                dfm_pairs = load_dfm_pairs()
            except Exception:
                logger.warning("DFM pairs could not be loaded; Check Articolo runs without them", exc_info=True)
                dfm_pairs = set()
            ordine_med.compute_check_articolo(records, dfm_pairs)

            machine_totals = self._machine_totals_snapshot
            if machine_totals is None:
                machine_totals = {}
                try:
                    st = self._situazione_tab
                    situation_df = getattr(st, "current_df", None)
                    copertura_df = getattr(st, "loaded_frames", {}).get("copertura") if st is not None else None
                    if situation_df is not None and copertura_df is not None:
                        import calculate.situazione as situazione_logic
                        machine_totals = situazione_logic.compute_machine_totals(situation_df, copertura_df)
                except Exception:
                    logger.warning("Machine totals could not be computed; delivery dates are left unassigned", exc_info=True)
                    machine_totals = {}
            ordine_med.assign_consegna(records, machine_totals)
            ordine_med.compute_data_riconsegna(records)

            densita_map, _errors = load_densita_query(self.densita_path if self.densita_path and self.densita_path.is_file() else None)

            filato_inventory = ordine_med.load_filato_inventory(
                self.magazino_path if self.magazino_path and self.magazino_path.is_file() else None
            )
            availability = ordine_med.compute_filato_availability(records, densita_map, filato_inventory)
            missing_articles = sorted({a.articolo for a in availability if a.mag_rocche is None})
            if missing_articles and self._on_notification:
                self._on_notification(
                    "ordine-med-filato-missing:" + ",".join(missing_articles),
                    "Filato X Tinturia missing in Magazino Filato",
                    "The following article(s) are not present in Magazino Filato: " + ", ".join(missing_articles),
                    "Ordine Med",
                    "high",
                )

            output_dir = self.output_path
            output_file = output_dir / "Ordine_MED.xlsx"
            hidden_columns = getattr(self, "_hidden_columns_snapshot", None) or {}
            ordine_med.export_ordine_med_workbook(output_file, records, availability, hidden_columns=hidden_columns)
            prezzi_file = ordine_med.next_prezzi_path(output_dir)
            ordine_med.export_prezzi_workbook(prezzi_file, records, hidden_columns=hidden_columns.get("Prezzi"))
            if self._erp_enabled_snapshot:
                if not self.erp_folder or not self.erp_folder.is_dir():
                    raise ValueError("ERP extraction is enabled but no ERP Files Folder is selected.")
                ordine_med.export_erp_order_workbook(
                    self.erp_folder / "EXCEL PER ORDINE VENDITA EGITTO.xlsx", records
                )
            if self._filato_enabled_snapshot:
                if not self.filato_folder or not self.filato_folder.is_dir():
                    raise ValueError("Filato extraction is enabled but no Filato folder is selected.")
                ordine_med.export_filato_availability_workbook(
                    self.filato_folder / FILATO_FILE_NAME, availability, source_path=output_file
                )

            shortage_count = sum(1 for a in availability if a.disponibilita == "NO")
            extra = f" — {shortage_count} short" if shortage_count else ""
            self._set_status(f"✅ Done — {len(records)} row(s){extra}")
            post_to_ui(self, lambda: messagebox.showinfo("Ordine MED", f"Created:\n{output_file}\n{prezzi_file}{extra}"))
        except Exception as exc:
            if self._logger:
                self._logger.exception("Ordine MED conversion failed")
            self._set_status(f"Error: {exc}")
            post_to_ui(self, lambda exc=exc: messagebox.showerror("Conversion error", str(exc)))
        finally:
            post_to_ui(self, lambda: (self._btn_convert.config(state="normal"), self._reset_bagno_controls()))
