from __future__ import annotations

from utility import auth
import threading
from exporters.master_formats import FILATO_FILE_NAME
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from utility.master_data import raw_articolo_for
from utility.path_manager import source_path
from utility.utils import keep_window_on_top, bind_escape_to_close
from .biglietti_exports import (
    RawYarnMatch,
    _filato_rows,
    delete_shared_dispo,
    delete_shared_rows,
    delete_shipped_shared_rows,
    export_filato_full,
    export_word,
    load_create_excel_records,
    move_pg_x_to_orders,
    pg_x_batch_stock_status,
    remove_uploaded_pgx_rows,
    save_pg_x_partita,
    update_order_row,
    update_pg_x_row,
)
from utility.ui_thread import post_to_ui
from calculate.raw_batch import is_assigned_raw
from .shared_order_logic import build_auto_assign_suggestions

# A worker's result is not thrown away just because a modal dialog is open when it is ready: post_to_ui(retry_for=...)
# keeps trying from the worker thread for this long (seconds) and delivers the result as soon as the dialog is closed.
RESULT_RETRY_SECONDS = 10.0


def _upload_partita_key(value):
    text = " ".join(str(value or "").split())
    try:
        number = float(text.replace(",", "."))
    except ValueError:
        return text.casefold()
    return str(int(number)) if number.is_integer() else str(number)


# Smart Auto-Assign preview table.  The identifying columns follow the order of
# Situazione Generale (Cliente, Articolo, ..., Codice, Colore, ..., Partita, Rocche).
AUTO_ASSIGN_COLUMNS = (
    "check", "cliente", "articolo", "codice", "colore", "partita_col",
    "rocche", "suggested_partita", "available_rocche",
)
AUTO_ASSIGN_HEADINGS = {
    "check": "Assign", "cliente": "Cliente", "articolo": "Articolo", "codice": "Codice",
    "colore": "Colore", "partita_col": "Partita Col", "rocche": "Rocche Needed",
    "suggested_partita": "Suggested Partita GG", "available_rocche": "Stock Rocche",
}
AUTO_ASSIGN_WIDTHS = {
    "check": 65, "cliente": 150, "articolo": 105, "codice": 85, "colore": 130,
    "partita_col": 105, "rocche": 105, "suggested_partita": 130, "available_rocche": 100,
}


class SharedOrdersActionsMixin:
    """Actions of the shared orders window, mixed into BigliettiTab.

    Everything that changes the shared Excel (Orders / PG-X sheets): assigning
    Partita GG to PG-X rows (one by one, by upload, or by the automatic match),
    printing Biglietti for the selected rows, and deleting shipped colours.  Each
    long operation runs on a worker thread and reports back through post_to_ui().
    """
    @staticmethod
    def _toggle_child_maximize(window: tk.Toplevel) -> None:
        try:
            window.state("normal" if window.state() == "zoomed" else "zoomed")
        except tk.TclError:
            pass
    @staticmethod
    def _start_child_drag(window: tk.Toplevel, event) -> None:
        window._drag_origin = (event.x_root, event.y_root, window.winfo_x(), window.winfo_y())
    @staticmethod
    def _drag_child(window: tk.Toplevel, event) -> None:
        origin = getattr(window, "_drag_origin", None)
        if origin is None:
            return
        start_x, start_y, window_x, window_y = origin
        window.geometry(f"+{window_x + event.x_root - start_x}+{window_y + event.y_root - start_y}")
    @staticmethod
    def _restore_child_window(window: tk.Toplevel) -> None:
        try:
            window.state("normal")
            window.deiconify()
        except tk.TclError:
            pass
    def _save_pg_x_details_in_background(
        self, window, partita_col, values, datasets, refresh_records, rebuild,
        partita_gg_var, sheet_name="PG-X", allow_article_mismatch=False,
    ):
        """Persist the PG-X editor fields, then apply the normal Partita GG flow."""
        if getattr(self, "_pg_x_saving", False):
            return
        self._pg_x_saving = True

        def as_number(text):
            value = str(text or "").strip()
            if not value:
                return ""
            try:
                number = float(value.replace(",", "."))
                return int(number) if number.is_integer() else number
            except ValueError:
                return value

        updates = {
            "Articolo": values.get("Articolo", ""),
            "Titolo": values.get("Titolo", ""),
            "Print": values.get("Print", ""),
            "Partita GG": values.get("Partita GG", ""),
            "Bagno": values.get("Bagno", ""),
            "Rocche": as_number(values.get("Rocche", "")),
            "M/C": values.get("M/C", ""),
        }

        def release_flag():
            self._pg_x_saving = False

        def worker():
            """Worker: apply the edited values to the row in the shared Excel (an Orders row, or a PG-X row), recomputing what depends on Partita GG, then reload the sheets."""
            try:
                partita_gg = str(values.get("Partita GG", "")).strip()
                if sheet_name == "Orders":
                    magazino_summary = None
                    if partita_gg:
                        _codes, _densita_map, _vmm_ratio_map, _prices, magazino_summary = self._load_common_sources()
                    result = update_order_row(
                        self.shared_excel_path, partita_col, updates,
                        magazino_summary=magazino_summary,
                        allow_article_mismatch=allow_article_mismatch,
                    )
                    if result["moved_to_pgx"]:
                        message = f"Moved {result['updated']} row(s) to PG-X."
                    else:
                        message = f"Updated {result['updated']} row(s) in Orders."
                else:
                    update_pg_x_row(self.shared_excel_path, partita_col, updates)
                    if partita_gg:
                        _codes, densita_map, vmm_ratio_map, _prices, magazino_summary = self._load_common_sources()
                        result = save_pg_x_partita(
                            self.shared_excel_path, partita_col, partita_gg,
                            densita_map=densita_map, vmm_ratio_map=vmm_ratio_map,
                            magazino_summary=magazino_summary,
                            allow_article_mismatch=allow_article_mismatch,
                        )
                        message = f"Moved {result['updated']} row(s) to Orders. Available raw yarn: {result['available']:g} rocche."
                    else:
                        result = {"updated": 1}
                        message = "PG-X color updated."
                new_datasets = {
                    "Orders": load_create_excel_records(self.shared_excel_path, sheet_name="Orders"),
                    "PG-X": load_create_excel_records(self.shared_excel_path, sheet_name="PG-X"),
                }
                post_to_ui(self, lambda: finish(new_datasets, message), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)
            except Exception as exc:
                post_to_ui(self, lambda exc=exc: fail(exc), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)

        def finish(new_datasets, message):
            self._pg_x_saving = False
            refresh_records(new_datasets)
            partita_gg_var.set("")
            rebuild()
            messagebox.showinfo("PG-X Saved", message, parent=window)

        def fail(exc):
            self._pg_x_saving = False
            text = str(exc)
            if self._on_notification and ("does not belong to article" in text or "open or locked" in text or "Cannot save" in text):
                self._on_notification("pgx-save-error", "PG-X save needs attention", text, "Shared Orders", "high")
            messagebox.showerror("PG-X Save Error", str(exc), parent=window)

        threading.Thread(target=worker, daemon=True).start()
    @auth.requires("can_edit")
    def _save_pg_x_in_background(self, window, partita_col, partita_gg, datasets, refresh_records, rebuild, partita_gg_var, allow_article_mismatch=False):
        """Save one Partita Col -> Partita GG assignment of a PG-X row on a worker thread.

        Writes it into the shared Excel (save_pg_x_partita), reloads the Orders and PG-X
        sheets and refreshes the window; a second save is ignored while one is running.
        """
        if getattr(self, "_pg_x_saving", False):
            return
        self._pg_x_saving = True

        def release_flag():
            self._pg_x_saving = False

        def worker():
            """Worker: save the Partita GG assignment into the shared Excel and reload the Orders and PG-X sheets."""
            try:
                _codes, densita_map, vmm_ratio_map, _prices, magazino_summary = self._load_common_sources()
                result = save_pg_x_partita(
                    self.shared_excel_path, partita_col, partita_gg,
                    densita_map=densita_map, vmm_ratio_map=vmm_ratio_map,
                    magazino_summary=magazino_summary,
                    allow_article_mismatch=allow_article_mismatch,
                )
                new_datasets = {
                    "Orders": load_create_excel_records(self.shared_excel_path, sheet_name="Orders"),
                    "PG-X": load_create_excel_records(self.shared_excel_path, sheet_name="PG-X"),
                }
                post_to_ui(self, lambda: finish(result, new_datasets), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)
            except Exception as exc:
                post_to_ui(self, lambda exc=exc: fail(exc), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)

        def finish(result, new_datasets):
            self._pg_x_saving = False
            refresh_records(new_datasets)
            partita_gg_var.set("")
            rebuild()
            messagebox.showinfo(
                "PG-X Saved",
                f"Updated {result['updated']} row(s). Available raw yarn: {result['available']:g} rocche.",
                parent=window,
            )

        def fail(exc):
            self._pg_x_saving = False
            text = str(exc)
            if self._on_notification and ("does not belong to article" in text or "open or locked" in text or "Cannot save" in text):
                self._on_notification("pgx-save-error", "PG-X save needs attention", text, "Shared Orders", "high")
            messagebox.showerror("PG-X Save Error", str(exc), parent=window)

        threading.Thread(target=worker, daemon=True).start()
    def _pg_x_row_action_in_background(self, window, action, partita_cols, sheet_name, datasets, refresh_records, rebuild):
        """Run a row action on a worker thread, then reload both sheets and refresh.

        "move" sends one PG-X row to Orders; anything else deletes every Partita Col
        in ``partita_cols`` from ``sheet_name`` (Orders or PG-X) through
        delete_shared_rows, which records each row in the history first.
        One action runs at a time.
        """
        if getattr(self, "_pg_x_action_running", False):
            return
        self._pg_x_action_running = True
        if isinstance(partita_cols, str):
            partita_cols = [partita_cols]

        def release_flag():
            self._pg_x_action_running = False

        def worker():
            try:
                if action == "move":
                    count = move_pg_x_to_orders(self.shared_excel_path, partita_cols[0])
                else:
                    # Unlike "Delete Shipped Colors", this is an explicit
                    # user deletion and is valid on both tabs.
                    count = delete_shared_rows(
                        self.shared_excel_path, partita_cols, sheet_name,
                    )
                new_datasets = {
                    "Orders": load_create_excel_records(self.shared_excel_path, sheet_name="Orders"),
                    "PG-X": load_create_excel_records(self.shared_excel_path, sheet_name="PG-X"),
                }
                post_to_ui(self, lambda: finish(count, new_datasets), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)
            except Exception as exc:
                post_to_ui(self, lambda exc=exc: fail(exc), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)

        def finish(count, new_datasets):
            self._pg_x_action_running = False
            refresh_records(new_datasets)
            rebuild()
            messagebox.showinfo(
                "PG-X" if action == "move" else sheet_name,
                f"{count} row(s) {'sent to Orders' if action == 'move' else 'deleted'}.",
                parent=window,
            )

        def fail(exc):
            self._pg_x_action_running = False
            messagebox.showerror("PG-X Error", str(exc), parent=window)

        threading.Thread(target=worker, daemon=True).start()

    @auth.requires("can_delete")
    def _delete_dispo_in_background(self, window, dispo_number, expected_count, datasets, refresh_records, rebuild):
        """Permanently remove every row for one Dispo from both shared-workbook sheets."""
        if getattr(self, "_pg_x_action_running", False) or getattr(self, "_delete_shipped_running", False):
            return messagebox.showwarning(
                "Action in Progress", "Wait for the current shared-workbook action to finish.", parent=window,
            )
        path = self.shared_excel_path
        if not path or not path.is_file():
            return messagebox.showwarning("Missing Shared Excel", "Select the shared Excel file first.", parent=window)
        self._pg_x_action_running = True

        def release_flag():
            self._pg_x_action_running = False

        def worker():
            try:
                deleted = delete_shared_dispo(path, dispo_number, expected_count)
                new_datasets = {
                    "Orders": load_create_excel_records(path, sheet_name="Orders"),
                    "PG-X": load_create_excel_records(path, sheet_name="PG-X"),
                }
                post_to_ui(
                    self, lambda: finish(deleted, new_datasets),
                    on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS,
                )
            except Exception as exc:
                post_to_ui(
                    self, lambda exc=exc: fail(exc),
                    on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS,
                )

        def finish(deleted, new_datasets):
            self._pg_x_action_running = False
            refresh_records(new_datasets)
            rebuild()
            messagebox.showinfo(
                "Delete Dispo", f"Dispo deleted permanently. {deleted} row(s) removed.",
                parent=window,
            )

        def fail(exc):
            self._pg_x_action_running = False
            messagebox.showerror("Delete Dispo Error", str(exc), parent=window)

        threading.Thread(target=worker, daemon=True).start()

    @auth.requires("can_delete")
    def _delete_shipped_colors(
        self, window, sheet_name, record_by_iid, sheet_by_iid,
        datasets, refresh_records, rebuild,
    ):
        """Delete from the shared Excel the colours already shipped according to the
        Uscita file.

        Needs the Uscita source (asks to upload it in Situazione otherwise), finds the
        matching rows of the sheet on a worker thread, asks for confirmation with the
        count, deletes them and refreshes the window.
        """
        if getattr(self, "_delete_shipped_running", False) or getattr(self, "_pg_x_action_running", False):
            return
        uscita_path = source_path("uscita", existing_only=True)
        if not uscita_path:
            return messagebox.showwarning(
                "Uscita File Required",
                "Upload the Uscita file in Situazione first, then try again.",
                parent=window,
            )
        self._delete_shipped_running = True

        def normalize(value):
            text = str(value or "").strip()
            try:
                number = float(text.replace(",", "."))
                return str(int(number)) if number.is_integer() else str(number)
            except ValueError:
                return text.casefold()

        def release_flag():
            self._delete_shipped_running = False

        def worker():
            """Worker: read the Uscita file and collect the rows of the sheet whose partita has already shipped."""
            try:
                from parsers.situazione_loaders import load_uscita
                uscita_df, errors = load_uscita(str(uscita_path))
                if errors or uscita_df is None or uscita_df.empty:
                    detail = "; ".join(errors) if errors else "The Uscita file has no valid shipped rows."
                    raise ValueError(detail)
                shipped = {normalize(value) for value in uscita_df["partita"].tolist() if normalize(value)}
                page_records = [
                    record for iid, record in record_by_iid.items()
                    if sheet_by_iid.get(iid) == sheet_name
                ]
                count = sum(1 for record in page_records if normalize(record.colored_batch) in shipped)
                post_to_ui(self, lambda: confirm_and_delete(count, shipped), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)
            except Exception as exc:
                post_to_ui(self, lambda exc=exc: shipped_delete_failed(exc, window), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)

        def confirm_and_delete(count, shipped):
            """Report how many shipped colours were found, ask for confirmation and delete them from the shared Excel."""
            if not count:
                self._delete_shipped_running = False
                return messagebox.showinfo(
                    "Delete Shipped Colors",
                    f"No shipped colors were found in {sheet_name}.",
                    parent=window,
                )
            if not messagebox.askyesno(
                "Delete Shipped Colors",
                f"{count} color(s) in {sheet_name} have already been shipped.\n\nDelete them now?",
                parent=window,
            ):
                self._delete_shipped_running = False
                return

            def delete_worker():
                try:
                    deleted = delete_shipped_shared_rows(self.shared_excel_path, shipped, sheet_name)
                    new_datasets = {
                        "Orders": load_create_excel_records(self.shared_excel_path, sheet_name="Orders"),
                        "PG-X": load_create_excel_records(self.shared_excel_path, sheet_name="PG-X"),
                    }
                    post_to_ui(self, lambda: delete_finished(deleted, new_datasets), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)
                except Exception as exc:
                    post_to_ui(self, lambda exc=exc: shipped_delete_failed(exc, window), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)

            threading.Thread(target=delete_worker, daemon=True).start()

        def delete_finished(deleted, new_datasets):
            self._delete_shipped_running = False
            refresh_records(new_datasets)
            rebuild()
            messagebox.showinfo(
                "Delete Shipped Colors",
                f"Deleted {deleted} shipped color(s) from {sheet_name}.",
                parent=window,
            )

        def shipped_delete_failed(exc, parent):
            self._delete_shipped_running = False
            messagebox.showerror("Delete Shipped Colors", str(exc), parent=parent)

        threading.Thread(target=worker, daemon=True).start()
    _KIND_BY_CODE = {"3009": "elvy", "3004": "med", "3019": "el_kamal"}

    def _template_for_code(self, customer_code: str):
        """The Biglietti template of the customer with this ERP code (None when it has none)."""
        return self.template_for(self._KIND_BY_CODE.get(str(customer_code), "elvy"))

    def _ticket_files(self, destination: Path, records) -> list[tuple[Path, Path, list]]:
        """[(file, template, records)]: the selected rows grouped by the Biglietti template of their customer.  One group
        is written to ``destination``; with several groups each goes to ``destination`` + the customers' names."""
        groups: dict[Path, list] = {}
        for record in records:
            groups.setdefault(self._template_for_code(record.customer_code), []).append(record)
        files = []
        for template, group in groups.items():
            names = sorted({self._customer_name_for_code(r.customer_code) for r in group})
            target = destination if len(groups) == 1 else destination.with_name(
                f"{destination.stem}_{'_'.join(names)}{destination.suffix}")
            files.append((target, template, group))
        return files

    def _customer_name_for_code(self, customer_code: str) -> str:
        return {"3009": "ELVY", "3004": "MED", "3019": "EL_KAMAL"}.get(str(customer_code), str(customer_code))

    def _print_selected_shared(
        self, window, selected: dict[str, bool], record_by_iid: dict[str, object],
        move_assigned_pg_x: bool = False,
    ):
        """Print Biglietti for the selected rows: needs the template and a selection, writes to one stable output file (each print replaces the previous one) and runs the printing worker."""
        records = [record_by_iid[iid] for iid, is_selected in selected.items() if is_selected]
        if not records:
            return messagebox.showwarning("No Orders Selected", "Select at least one color to print.", parent=window)
        missing = sorted({self._customer_name_for_code(r.customer_code) for r in records
                          if self._template_for_code(r.customer_code) is None})
        if missing:
            return messagebox.showwarning(
                "Missing Template", "Select the Forma Biglietti of " + ", ".join(missing)
                + " first: open “Biglietto…” on its page.", parent=window)
        # Keep one stable output file: every print replaces the previous
        # document with only the records passed in this time. Shared by
        # both "Print Selected Biglietti" (checked rows) and "Print
        # Assigned PG-X" (assigned rows) -- named neither "..._Selected"
        # (looked like the wrong button had run when Print Assigned PG-X
        # produced it) nor "Biglietti.docx" (that name is the *template*
        # file selected above, usually kept in this same folder -- reusing
        # it here would silently overwrite the user's own template).
        destination = self.shared_excel_path.parent / "Biglietti_Stampati.docx"
        pg_x_partita_cols = []
        if move_assigned_pg_x:
            pg_x_partita_cols = list(dict.fromkeys(
                str(record.colored_batch)
                for record in records
                if is_assigned_raw(record.raw_batch, record.customer_code)
            ))
        window.destroy()
        self._set_convert_buttons_state("disabled")
        self._set_status("Creating selected Biglietti from shared Excel in progress...")
        threading.Thread(
            target=self._worker_shared_biglietti,
            args=(records, destination, pg_x_partita_cols),
            daemon=True,
        ).start()
    def _worker_shared_biglietti(self, records, destination: Path, pg_x_partita_cols=None):
        """Print Biglietti for the selected shared-order rows (worker thread).

        Writes the Word tickets, then -- separately, so a failure here cannot hide the
        tickets that were printed -- the Filato X Tinturia file for the rows that have a
        Partita GG, and moves the printed PG-X rows to Orders.  Reports each outcome.
        """
        lines = []
        had_error = False
        try:
            # Each ticket follows the column choice made for its customer on the Biglietti page.
            from utility.column_selection import ticket_hidden_by_customer_code
            hidden = ticket_hidden_by_customer_code()
            # Each customer has its own Biglietti template: customers that share one template are printed together
            # into the usual file, any other group goes to a file named after its customers.
            created = []
            for target, template, group in self._ticket_files(destination, records):
                export_word(target, template, group, stem="Selected Orders", hidden_columns=hidden)
                created.append(target)
            self._set_status(f"Created {len(records)} selected Biglietti.")
            lines.append("Created:\n" + "\n".join(str(path) for path in created))
        except Exception as exc:
            self._logger.exception("Shared Excel Biglietti (Word) failed")
            had_error = True
            lines.append(f"Biglietti (.docx) FAILED:\n{exc}")

        # Replace the shared Filato file for every print run. Rows without an
        # assigned raw batch contribute nothing, but must still clear stale
        # yarn rows left by the previous run.
        filato_records = [
            record for record in records
            if is_assigned_raw(record.raw_batch, record.customer_code)
        ]
        try:
            rows = []
            if filato_records:
                _codes, _density, _vmm, _prices, summary = self._load_common_sources()
                rows = _filato_rows(filato_records, [], summary)
            filato_path = self.shared_excel_path.parent / FILATO_FILE_NAME
            export_filato_full(filato_path, [
                RawYarnMatch(
                    articolo=str(row.get("Articolo", "")), titolo=str(row.get("Titolo", "")),
                    partita=str(row.get("Partita", "")), rocce=float(row.get("Rocche", 0) or 0),
                    peso=float(row.get("Peso", 0) or 0), label=str(row.get("تحضير خام", "تحضير خام")),
                )
                for row in rows
            ])
            lines.append(f"\nRaw yarn to prepare ({len(rows)} row(s)):\n{filato_path}")
        except Exception as exc:
            self._logger.exception("Shared Excel Biglietti (Filato X Tinturia) failed")
            had_error = True
            lines.append(f"\nFilato X Tinturia FAILED:\n{exc}")

        moved = 0
        for partita_col in pg_x_partita_cols or []:
            try:
                moved += move_pg_x_to_orders(self.shared_excel_path, partita_col)
            except Exception as exc:
                self._logger.exception("Shared Excel Biglietti (move to Orders) failed for %s", partita_col)
                had_error = True
                lines.append(f"\nCould not move {partita_col} to Orders:\n{exc}")
        if moved:
            lines.append(f"\nMoved {moved} PG-X row(s) to Orders.")

        if had_error:
            self._set_status("Completed with errors -- see details.")
            post_to_ui(self, lambda: messagebox.showwarning("Biglietti", "\n".join(lines)))
        else:
            post_to_ui(self, lambda: messagebox.showinfo("Biglietti", "\n".join(lines)))
        post_to_ui(self, lambda: self._set_convert_buttons_state("normal"))
    @auth.requires("can_import_data")
    def _upload_pgx_gg_file(self, parent_window, datasets, refresh_records, rebuild, partita_gg_var):
        """Read a two-column Partita Col/Partita GG file and assign every PG-X row."""
        if getattr(self, "_pgx_upload_running", False):
            messagebox.showinfo("PG-X Upload", "An upload is already running. Please wait for it to finish.",
                                parent=parent_window)
            return
        path = filedialog.askopenfilename(parent=parent_window, title="Upload PG-X Partita file", filetypes=[("Excel files", "*.xlsx *.xlsm")])
        if not path:
            return
        import openpyxl
        try:
            wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
            ws = wb.active
            headers = [str(cell.value or "").strip().casefold().replace(" ", "") for cell in next(ws.iter_rows(min_row=1, max_row=1))]
            col_col = next((i for i, value in enumerate(headers) if value in {"partitacol", "partita-col", "partita"}), None)
            col_gg = next((i for i, value in enumerate(headers) if value in {"partitagg", "partita-gg", "rawbatch"}), None)
            if col_col is None or col_gg is None:
                wb.close()
                return messagebox.showerror("PG-X Upload", "The file must contain exactly the required headers: Partita Col and Partita GG.", parent=parent_window)
            pairs = [
                (row_number, row[col_col], row[col_gg])
                for row_number, row in enumerate(
                    ws.iter_rows(min_row=2, values_only=True), start=2,
                )
                if row[col_col] not in (None, "") and row[col_gg] not in (None, "")
            ]
            wb.close()
        except Exception as exc:
            return messagebox.showerror("PG-X Upload", str(exc), parent=parent_window)
        if not pairs:
            return messagebox.showinfo("PG-X Upload", "No Partita Col/Partita GG rows were found.", parent=parent_window)

        self._pgx_upload_running = True

        def release_flag():
            self._pgx_upload_running = False

        def inspect_file():
            """Worker of the PG-X upload: read the uploaded Partita Col / Partita GG pairs and
            check each against the PG-X rows and the magazino stock, sorting them into
            ready, missing-stock and error lists for the confirmation step.
            """
            try:
                _codes, densita_map, vmm_ratio_map, _prices, summary = self._load_common_sources()
                pgx_records = load_create_excel_records(self.shared_excel_path, sheet_name="PG-X")
                records_by_partita = {}
                for record in pgx_records:
                    key = _upload_partita_key(record.colored_batch)
                    records_by_partita.setdefault(key, []).append(record)
                ready = []
                missing = []
                errors = []
                for source_row, partita_col, partita_gg in pairs:
                    article_rows = records_by_partita.get(_upload_partita_key(partita_col), [])
                    if not article_rows:
                        errors.append(f"{partita_col}: no matching Partita Col remains in PG-X.")
                        continue
                    status = pg_x_batch_stock_status(
                        [record.article for record in article_rows], str(partita_gg), summary,
                    )
                    if status == "available":
                        ready.append((source_row, partita_col, partita_gg, False))
                    elif status == "missing":
                        missing.append((source_row, partita_col, partita_gg))
                    else:
                        required = ", ".join(sorted({
                            raw_articolo_for(record.article)
                            for record in article_rows
                        }))
                        errors.append(
                            f"{partita_col}: Partita GG {partita_gg} exists in Magazino "
                            f"but is not for the required raw article(s) {required}; not loaded."
                        )
                post_to_ui(self, lambda: confirm_missing(ready, missing, errors, densita_map, vmm_ratio_map, summary), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)
            except Exception as exc:
                post_to_ui(self, lambda exc=exc: fail_upload(exc), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)

        def confirm_missing(ready, missing, errors, densita_map, vmm_ratio_map, summary):
            # Any failure here (for example the window was closed while the
            # question was open) must release the "upload running" flag, or every
            # later upload would be silently ignored until the app restarts.
            try:
                _confirm_missing(ready, missing, errors, densita_map, vmm_ratio_map, summary)
            except Exception as exc:  # noqa: BLE001
                fail_upload(exc)

        def _confirm_missing(ready, missing, errors, densita_map, vmm_ratio_map, summary):
            """Ask whether to accept the PG-X upload rows whose Partita GG is not in Magazino, then apply the approved ones."""
            approved = []
            if missing:
                details = "\n".join(
                    f"Partita Col {part_col} / Partita GG {part_gg}"
                    for _source_row, part_col, part_gg in missing
                )
                if messagebox.askyesno(
                    "PG-X Upload - Raw batch not in Magazino",
                    "These Partita GG values are not present in Magazino. "
                    "Load them anyway despite the warning?\n\n"
                    f"{details}",
                    parent=parent_window,
                ):
                    approved = [
                        (source_row, part_col, part_gg, True)
                        for source_row, part_col, part_gg in missing
                    ]
                else:
                    errors.extend(
                        f"{part_col}: skipped because Partita GG {part_gg} is not in Magazino."
                        for _source_row, part_col, part_gg in missing
                    )
            threading.Thread(
                target=apply_upload,
                args=(ready + approved, errors, densita_map, vmm_ratio_map, summary),
                daemon=True,
            ).start()

        def apply_upload(assignments, errors, densita_map, vmm_ratio_map, summary):
            """Apply the confirmed PG-X upload: save every assignment into the shared Excel,
            remove the uploaded source rows that succeeded, and collect the errors.
            """
            updated = 0
            source_rows_removed = 0
            successful_source_rows = []
            for source_row, partita_col, partita_gg, allow_missing in assignments:
                try:
                    result = save_pg_x_partita(
                        self.shared_excel_path, str(partita_col), str(partita_gg),
                        densita_map=densita_map, vmm_ratio_map=vmm_ratio_map,
                        magazino_summary=summary,
                        allow_missing_magazino_batch=allow_missing,
                        move_to_orders=False,
                    )
                    updated += int(result.get("updated", 0))
                    successful_source_rows.append(source_row)
                except Exception as exc:
                    errors.append(f"{partita_col}: {exc}")
            if successful_source_rows:
                try:
                    source_rows_removed = remove_uploaded_pgx_rows(
                        path, successful_source_rows,
                    )
                except Exception as exc:
                    errors.append(
                        "Rows were assigned, but could not be removed from the uploaded file: "
                        f"{exc}"
                    )
            try:
                new_datasets = {
                    "Orders": load_create_excel_records(self.shared_excel_path, sheet_name="Orders"),
                    "PG-X": load_create_excel_records(self.shared_excel_path, sheet_name="PG-X"),
                }
                post_to_ui(self, lambda: finish_upload(updated, source_rows_removed, errors, new_datasets), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)
            except Exception as exc:
                post_to_ui(self, lambda exc=exc: fail_upload(exc), on_dropped=release_flag, retry_for=RESULT_RETRY_SECONDS)

        def finish_upload(updated, source_rows_removed, errors, new_datasets):
            self._pgx_upload_running = False
            refresh_records(new_datasets)
            rebuild()
            summary_text = f"Assigned {updated} row(s)."
            if source_rows_removed:
                summary_text += (
                    f"\nRemoved {source_rows_removed} processed row(s) from the uploaded file."
                )
            if errors:
                summary_text += "\n\nWarnings / rows not loaded:\n" + "\n".join(errors)
            messagebox.showinfo("PG-X Upload", summary_text, parent=parent_window)

        def fail_upload(exc):
            self._pgx_upload_running = False
            try:
                messagebox.showerror("PG-X Upload", str(exc), parent=parent_window)
            except Exception:  # noqa: BLE001 -- the window may already be gone
                self._logger.exception("PG-X Upload failed: %s", exc)

        threading.Thread(target=inspect_file, daemon=True).start()
    def _smart_auto_assign_pg_x(self, parent_window, datasets, refresh_records, rebuild, partita_gg_var):
        """Automatically match available raw yarn in Magazino Filato with PG-X rows,
        display an interactive approval modal, and move matched rows to Orders."""
        pgx_records = datasets.get("PG-X", [])
        if not pgx_records:
            return messagebox.showinfo("Smart Auto-Assign", "There are no PG-X rows in the current order dataset.", parent=parent_window)

        try:
            _codes, _densita, _vmm, _prices, magazino_summary = self._load_common_sources()
        except Exception as exc:
            return messagebox.showerror("Magazino Load Error", f"Could not load Magazino Filato stock:\n{exc}", parent=parent_window)

        if magazino_summary is None or magazino_summary.empty:
            return messagebox.showinfo("No Stock Data", "Magazino Filato stock is empty or not uploaded.", parent=parent_window)

        suggestions = build_auto_assign_suggestions(pgx_records, magazino_summary)

        if not suggestions:
            return messagebox.showinfo("Smart Auto-Assign", "No matching raw-yarn stock found in Magazino Filato for current PG-X rows.", parent=parent_window)

        preview = tk.Toplevel(parent_window)
        bind_escape_to_close(preview)
        keep_window_on_top(preview)
        preview.title("⚡ Smart Auto-Assign Matches")
        preview.geometry("1010x460")
        preview.minsize(820, 350)
        preview.transient(parent_window)
        preview.grab_set()

        header_frame = ttk.Frame(preview, padding=10)
        header_frame.pack(fill="x")
        ttk.Label(
            header_frame,
            text=f"Found {len(suggestions)} auto-match(es) for PG-X rows in Magazino Filato!\nReview and select matches to approve:",
            font=("Segoe UI", 10, "bold"), foreground="#16324f",
        ).pack(anchor="w")

        table_frame = ttk.Frame(preview, padding=(10, 0, 10, 10))
        table_frame.pack(fill="both", expand=True)

        columns = AUTO_ASSIGN_COLUMNS
        headings = AUTO_ASSIGN_HEADINGS
        widths = AUTO_ASSIGN_WIDTHS

        tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=10)
        for col in columns:
            tree.heading(col, text=headings[col])
            tree.column(col, width=widths[col], anchor="center")
        vsb = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        checked = {i: True for i in range(len(suggestions))}

        def render_tree():
            tree.delete(*tree.get_children())
            for idx, item in enumerate(suggestions):
                chk = "☑" if checked[idx] else "☐"
                values = (
                    chk, item["cliente"], item["articolo"], item["codice"], item["colore"], item["partita_col"],
                    item["rocche"], item["suggested_partita"], f"{item['available_rocche']:g}",
                )
                tree.insert("", "end", iid=str(idx), values=values)

        render_tree()

        def toggle_check(event):
            iid = tree.identify_row(event.y)
            if iid:
                idx = int(iid)
                checked[idx] = not checked[idx]
                render_tree()

        tree.bind("<ButtonRelease-1>", toggle_check)

        btn_frame = ttk.Frame(preview, padding=10)
        btn_frame.pack(fill="x")

        def approve_matches():
            selected_suggestions = [suggestions[i] for i, is_chk in checked.items() if is_chk]
            if not selected_suggestions:
                return messagebox.showwarning("No Matches Selected", "Select at least one match to approve.", parent=preview)
            preview.destroy()
            self._apply_auto_assigned_matches(parent_window, selected_suggestions, datasets, refresh_records, rebuild, partita_gg_var)

        ttk.Button(btn_frame, text=f"✅ Approve & Assign Matches ({len(suggestions)})", command=approve_matches).pack(side="right", padx=4)
        ttk.Button(btn_frame, text="Cancel", command=preview.destroy).pack(side="right", padx=4)
    def _apply_auto_assigned_matches(self, parent_window, selected_suggestions, datasets, refresh_records, rebuild, partita_gg_var):
        """Assign the stock suggested by the automatic match to the chosen PG-X rows.

        Shows a small "Assigning Stock..." window and, on a worker thread, saves each
        suggested Partita GG (never accepting an article mismatch); the rows stay in
        PG-X so the user can check them before they move to Orders.
        """
        loading = tk.Toplevel(parent_window)
        loading.title("Assigning Stock...")
        loading.geometry("340x100")
        keep_window_on_top(loading)
        ttk.Label(loading, text="Assigning Partita GG...", padding=20).pack()

        def worker():
            """Worker: save each suggested Partita GG into the shared Excel and count the updated rows."""
            updated_count = 0
            try:
                _codes, densita_map, vmm_ratio_map, _prices, magazino_summary = self._load_common_sources()
                for item in selected_suggestions:
                    partita_col = item["partita_col"]
                    partita_gg = item["suggested_partita"]
                    res = save_pg_x_partita(
                        self.shared_excel_path, partita_col, partita_gg,
                        densita_map=densita_map, vmm_ratio_map=vmm_ratio_map,
                        magazino_summary=magazino_summary,
                        allow_article_mismatch=False,
                        # Leave the assigned rows in PG-X: the user checks them and
                        # moves them to Orders himself, through "Print Assigned PG-X".
                        move_to_orders=False,
                    )
                    updated_count += res.get("updated", 0)

                new_datasets = self._reload_shared_datasets()
                post_to_ui(self, lambda: finish(loading, new_datasets, updated_count), retry_for=RESULT_RETRY_SECONDS)
            except Exception as exc:
                # Rows saved before the failure stay assigned in the workbook: show them in the table too.
                partial_datasets = None
                if updated_count:
                    try:
                        partial_datasets = self._reload_shared_datasets()
                    except Exception:  # noqa: BLE001 -- the error below is the one the user needs; the table refreshes later
                        self._logger.warning("Auto-Assign: could not re-read the workbook after the failure", exc_info=True)
                post_to_ui(self, lambda exc=exc: fail(loading, exc, partial_datasets), retry_for=RESULT_RETRY_SECONDS)

        def finish(loading, new_datasets, updated_count):
            if loading.winfo_exists():
                loading.destroy()
            refresh_records(new_datasets)
            partita_gg_var.set("")
            rebuild()
            messagebox.showinfo(
                "Auto-Assign Complete",
                f"Assigned Partita GG for {updated_count} row(s) -- they stay in PG-X.\n\n"
                "To print their Biglietti, request the raw yarn and move them to Orders, "
                "use \"Print Assigned PG-X\" in the PG-X tab.",
                parent=parent_window,
            )

        def fail(loading, exc, partial_datasets=None):
            if loading.winfo_exists():
                loading.destroy()
            if partial_datasets is not None:        # the rows saved before the failure: the table must show them
                refresh_records(partial_datasets)
                partita_gg_var.set("")
                rebuild()
            text = str(exc)
            if self._on_notification and ("does not belong to article" in text or "open or locked" in text or "Cannot save" in text):
                self._on_notification("pgx-save-error", "PG-X assignment needs attention", text, "Shared Orders", "high")
            messagebox.showerror("Auto-Assign Error", str(exc), parent=parent_window)

        threading.Thread(target=worker, daemon=True).start()

    def _reload_shared_datasets(self) -> dict:
        """Read the Orders and PG-X sheets of the shared workbook again (worker thread: no Tk)."""
        return {
            "Orders": load_create_excel_records(self.shared_excel_path, sheet_name="Orders"),
            "PG-X": load_create_excel_records(self.shared_excel_path, sheet_name="PG-X"),
        }

    def _assigned_pgx_records(self, current_sheet_name: str, record_by_iid: dict[str, object], sheet_by_iid: dict[str, str] = None):
        """The PG-X rows "Print Assigned PG-X" prints: those holding one of our own raw
        batches.  A MED row whose Partita GG is the customer's lot (a number not
        starting with 1) is still waiting for raw yarn and is left out."""
        if current_sheet_name != "PG-X":
            return []
        return [
            record for iid, record in record_by_iid.items()
            if (sheet_by_iid.get(iid) == "PG-X" if sheet_by_iid else iid.startswith("PG-X-"))
            and is_assigned_raw(getattr(record, "raw_batch", ""), getattr(record, "customer_code", ""))
        ]
    def _print_assigned_pgx(self, window, current_sheet_name: str, record_by_iid: dict[str, object], sheet_by_iid: dict[str, str] = None):
        """Print every assigned PG-X row (see _assigned_pgx_records) and move it to Orders."""
        if current_sheet_name != "PG-X":
            return
        records = self._assigned_pgx_records(current_sheet_name, record_by_iid, sheet_by_iid)
        if not records:
            return messagebox.showinfo("Print Assigned PG-X", "No PG-X row has a Partita GG assigned yet.", parent=window)
        by_iid = {str(index): record for index, record in enumerate(records)}
        sel = {str(index): True for index in range(len(records))}
        self._print_selected_shared(window, sel, by_iid, move_assigned_pg_x=True)
