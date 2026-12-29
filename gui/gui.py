"""
gui.py — Tkinter user interface for the Delta Dyeing PDF-to-Excel converter.

Layout
------
┌─────────────────────────────────────────────────┐
│  [Purchase Orders] [Bolla]   <- tabs             │
├─────────────────────────────────────────────────│
│   (tab content — see _build_po_tab /             │
│    _build_bolla_tab)                             │
├─────────────────────────────────────────────────│
│  Log window (scrollable, shared by both tabs)    │
└─────────────────────────────────────────────────┘

Purchase Orders tab
    UI and conversion workflow: gui/workflows/purchase_orders.py

Bolla tab
    Input (PDF/Folder/Output) -> Options+Convert -> Progress
    Parses Italian delivery-note ("Bolla") PDFs via bolla_parser.py and
    exports an "Items" + "Totals" workbook via bolla_exporter.py.
    UI and conversion workflow: gui/workflows/bolla.py

Elvy Invoice workflow: gui/workflows/elvy_invoice.py
"""

from __future__ import annotations

from utility import auth
import faulthandler
import logging
import os
import queue
import sys
import threading
import time
import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from utility.magazino_cache import load_magazino_cache
from utility.utils import APP_DATA_DIR, load_settings, logger, save_settings
from utility.updater import (
    APP_VERSION, ReleaseInfo, check_for_updates_async, consume_update_failure_notice, download_installer,
    helper_not_started_message, install_update,
)
from utility import notifications
from utility.backup import BACKUP_DIR, create_backup, daily_backup, restore_backup
from gui.modern_widgets import RoundedButton
from utility.utils import keep_window_on_top

# Keep the existing button call sites and their commands, but render them as
# rounded pill controls throughout the application.
ttk.Button = RoundedButton

from gui.workflows import (
    BollaWorkflowMixin,
    ElvyInvoiceWorkflowMixin,
    PurchaseOrderWorkflowMixin,
)
from utility.ui_thread import post_to_ui
from utility import source_hub
from gui.source_bar import SourceBar
from gui.notifications_window import NOTIFICATION_COLUMNS, NotificationsWindow  # noqa: F401 -- NOTIFICATION_COLUMNS stays importable from here


def _resource_path(filename: str) -> Path:
    """
    Resolve the path to a bundled resource (e.g. icon.ico) so it works both
    when running from source and when frozen by PyInstaller.

    A frozen --onedir build extracts/keeps bundled data files next to the
    .exe under ``sys._MEIPASS`` — a plain ``Path(__file__).parent`` lookup
    (which works fine in dev mode) resolves to the wrong place once frozen,
    since gui.py itself no longer lives on disk as a real file at runtime.
    """
    # In source mode this file lives under ui/, while bundled resources are
    # placed beside the executable at the project/bundle root.
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent.parent))
    return base / filename


def _first_text_input(widget):
    """Find the first editable text input on the currently selected page."""
    if widget.winfo_class() == "TNotebook":
        selected = widget.select()
        return _first_text_input(widget.nametowidget(selected)) if selected else None

    widget_class = widget.winfo_class()
    if widget_class in {"TEntry", "Entry", "TCombobox", "Combobox"}:
        if str(widget.cget("state")) not in {"disabled", "readonly"}:
            return widget

    for child in widget.winfo_children():
        target = _first_text_input(child)
        if target is not None:
            return target
    return None


def _search_text_input(widget):
    """Find an editable input that belongs to a Search/Cerca toolbar."""
    widget_class = widget.winfo_class()
    if widget_class in {"TEntry", "Entry"}:
        try:
            if str(widget.cget("state")) in {"disabled", "readonly"}:
                return None
        except tk.TclError:
            return None
        parent = widget.nametowidget(widget.winfo_parent())
        for sibling in parent.winfo_children():
            if sibling.winfo_class() not in {"TLabel", "Label"}:
                continue
            try:
                label = str(sibling.cget("text")).casefold()
            except tk.TclError:
                continue
            if "search" in label or "cerca" in label:
                return widget

    for child in widget.winfo_children():
        target = _search_text_input(child)
        if target is not None:
            return target
    return None


# ---------------------------------------------------------------------------
# Log handler that forwards records to the GUI log window via a thread-safe queue
# ---------------------------------------------------------------------------

class _QueueHandler(logging.Handler):
    """Push log records into a :class:`queue.Queue` for GUI consumption."""

    def __init__(self, log_queue: "queue.Queue[str]") -> None:
        super().__init__()
        self._queue = log_queue

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self._queue.put_nowait(msg)
        except Exception:  # noqa: BLE001
            self.handleError(record)


# ---------------------------------------------------------------------------
# Main Application Window
# ---------------------------------------------------------------------------

def pgx_schedule_enabled(prefs) -> bool:
    """True when the scheduled PG-X e-mail report is switched on and has a recipient."""
    schedule = (prefs or {}).get("pgx_report_schedule") or {}
    return bool(schedule.get("enabled") and str(schedule.get("recipient", "")).strip())


class ConverterApp(PurchaseOrderWorkflowMixin, BollaWorkflowMixin, ElvyInvoiceWorkflowMixin, tk.Tk):
    """
    Root Tk window.  All UI widgets live here.
    Business logic is dispatched to background threads to keep the UI responsive.
    """

    WINDOW_TITLE = f"Planning v{APP_VERSION}"
    WINDOW_MIN_W = 1000
    WINDOW_MIN_H = 760

    def __init__(self, require_login: bool = False) -> None:
        """Create the main window: title, size (about 90% of the screen, then maximised),
        global Escape-to-close handling, the window icon, and the startup splash; the
        heavy page construction is deferred to _build_ui so the window appears at once.
        """
        super().__init__()
        self.title(self.WINDOW_TITLE)
        self.minsize(self.WINDOW_MIN_W, self.WINDOW_MIN_H)
        self.resizable(True, True)
        # Give the application a useful initial size.  Without an explicit
        # geometry Tk can choose a size based on the currently selected page,
        # which makes the notebook tabs easy to miss on smaller displays or
        # with high-DPI scaling enabled.
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        initial_w = min(1400, max(self.WINDOW_MIN_W, int(screen_w * 0.90)))
        initial_h = min(900, max(self.WINDOW_MIN_H, int(screen_h * 0.90)))
        self.geometry(f"{initial_w}x{initial_h}")
        # Start maximized while keeping the normal Windows title bar and its
        # minimize/restore/close buttons available.
        try:
            self.state("zoomed")
        except tk.TclError:
            # Some non-Windows window managers do not support the zoomed state.
            pass
        self._set_window_icon()
        # Escape is intentionally global: operators frequently open several
        # lookup/edit windows and should never have to hunt for each X button.
        # The update dialog opts out because interrupting an in-flight update
        # can leave a partially downloaded installer.
        self.bind_all("<Escape>", self._close_child_windows, add="+")
        # All lookup windows use the same convention: when one contains a
        # Search field, it is ready for typing as soon as the window appears.
        self.bind_class("Toplevel", "<Map>", self._focus_toplevel_search, add="+")

        # ── Persisted state ───────────────────────────────────────────
        self._prefs = load_settings()

        # ── Purchase Orders tab state ─────────────────────────────────
        self._po_pdf_path: Path | None = None
        self._po_folder_path: Path | None = None
        self._po_output_dir: Path | None = None
        self._po_last_export_path: Path | None = None
        self._po_erp_export_dir: Path | None = None
        self._po_filato_export_dir: Path | None = None
        self._po_update_erp_file = tk.BooleanVar(value=True)
        self._po_update_filato_file = tk.BooleanVar(value=True)
        self._po_update_erp_file.trace_add(
            "write",
            lambda *_a: self._save_prefs(po_update_erp_file=self._po_update_erp_file.get()),
        )
        self._po_update_filato_file.trace_add(
            "write",
            lambda *_a: self._save_prefs(po_update_filato_file=self._po_update_filato_file.get()),
        )
        self._po_raw_yarn_path: Path | None = None
        # "First bagno" (Bagno Preposato) for Ordine Elvy -- same idea as the
        # Ordine Med tab; one-shot, cleared after every conversion.
        self._po_bagno_enabled = tk.BooleanVar(value=False)
        self._po_bagno_start = tk.StringVar(value="")
        self._po_bagno_enabled.trace_add(
            "write",
            lambda *_a: self._save_prefs(po_bagno_enabled=self._po_bagno_enabled.get()),
        )
        self._po_bagno_start.trace_add(
            "write",
            lambda *_a: self._save_prefs(po_bagno_start=self._po_bagno_start.get()),
        )

        # ── Bolla tab state ────────────────────────────────────────────
        self._bolla_pdf_path: Path | None = None
        self._bolla_folder_path: Path | None = None
        self._bolla_output_dir: Path | None = None
        self._bolla_one_per_file = tk.BooleanVar(value=False)

        # ── Elvy Invoice tab state ──────────────────────────────────────
        self._einv_pdf_path: Path | None = None
        self._einv_folder_path: Path | None = None
        self._einv_output_dir: Path | None = None
        self._einv_one_per_file = tk.BooleanVar(value=False)

        # Thread-safe log queue (shared by both tabs)
        self._log_queue: "queue.Queue[str]" = queue.Queue()
        self._shared_refresh_after_id = None

        # Let Tk paint the main window before constructing the tabs.  Several
        # tabs restore cached Excel data during construction; doing that before
        # mainloop starts makes Windows show an apparently frozen application.
        self._startup_label = ttk.Label(
            self,
            text="Planning is opening...",
            anchor="center",
            font=("Segoe UI", 14, "bold"),
        )
        # Use place so the loading message can stay visible while the real
        # notebook is built underneath it; mixing pack and grid on the root
        # would make Tk reject the layout.
        self._startup_label.place(relx=0.5, rely=0.5, anchor="center")
        self._pages_built = False
        self._startup_started = False
        self._login_window = None
        self._switch_session = None
        self._shortcut_tip = None
        self._shortcut_tip_job = None
        self._session = auth.enable() if require_login else None
        if self._session is None:
            self.after(50, self._finish_startup)
        else:
            # The pages are built behind the login window.  Building must not wait for a sign-in: the
            # packaged-EXE smoke test and the updater's health marker need a start that finishes on its own.
            self.withdraw()
            self._show_login()
            logger.info("Startup: login window shown; building pages behind it")
            self.after(250, self._finish_startup)       # let the login window paint first

    def _show_login(self) -> None:
        from gui.login_window import LoginWindow
        logger.info("Startup: preparing user accounts (data folder: %s)", APP_DATA_DIR)
        created = self._session.store.create_default_users()
        logger.info("Startup: accounts ready (%s new)", len(created))
        note = ""
        if created:
            path = auth.write_credentials_file(created, self._session.store.new_recovery_code())
            note = (f"First start: the passwords and the recovery code were saved to {path}" if path else
                    "First start: the password file could not be written. Check the folder permissions.")
        self._login_window = LoginWindow(self, self._session, self._reveal_when_ready, self.destroy, note)

    def _reveal_when_ready(self) -> None:
        """Show the program once somebody signed in AND the pages are built, whichever comes last."""
        if self._session is None or self._session.user is None:
            return
        if not self._pages_built:
            self._login_window.status.set("Loading application pages...")
            logger.info("Startup: signed in, waiting for the pages")
            return
        self._login_window.destroy()
        self._login_window = None
        user = self._session.user
        self.title(f"{self.WINDOW_TITLE} - {user.username} ({user.role})")
        self._refresh_permission_controls()
        self._apply_page_visibility()          # the pages were built before anybody had signed in
        self._select_landing_page()
        self.deiconify()
        try:
            self.state("zoomed")
        except tk.TclError:
            pass
        logger.info("Startup: main window shown (role: %s)", user.role)
        self._show_update_failure_notice()
        if auth.allowed("can_check_updates"):
            self._check_for_updates()

    def _switch_user(self) -> None:
        """Ask for the next user's credentials before changing the session."""
        if self._session is None or self._session.user is None or self._login_window is not None:
            return
        self._switch_session = auth.Session(self._session.store)
        from gui.login_window import LoginWindow
        self._login_window = LoginWindow(
            self,
            self._switch_session,
            self._finish_switch_user,
            self._cancel_switch_user,
        )
        # Keep Planning visible while the replacement login is shown above it.
        # A local grab prevents accidental clicks in the old user's window,
        # without making the application look as if it has closed.
        self._login_window.transient(self)
        self._login_window.attributes("-topmost", True)
        self._login_window.grab_set()
        self._login_window.focus_force()
        self._login_window.focus_username()

    def _finish_switch_user(self) -> None:
        """Commit a user switch only after the replacement credentials succeed."""
        if self._switch_session is None or self._switch_session.user is None:
            return

        keep = getattr(self, "_update_window", None)
        pending = list(self.winfo_children())
        while pending:                                # windows opened by the previous user, at any depth
            child = pending.pop()
            if isinstance(child, tk.Toplevel) and child not in (keep, self._login_window):
                child.destroy()
            else:
                pending.extend(child.winfo_children())

        self._session.user = self._switch_session.user
        self._switch_session = None
        self._apply_page_visibility()
        try:
            self._login_window.grab_release()
            self._login_window.attributes("-topmost", False)
        except tk.TclError:
            pass
        self._login_window.destroy()
        self._login_window = None
        self.title(f"{self.WINDOW_TITLE} - {self._session.user.username} ({self._session.user.role})")
        self._refresh_permission_controls()
        self._select_landing_page()
        self.deiconify()
        try:
            self.state("zoomed")
        except tk.TclError:
            pass
        self.focus_force()

    def _cancel_switch_user(self) -> None:
        """Close the switch dialog without logging out or closing Planning."""
        self._switch_session = None
        if self._login_window is not None:
            try:
                self._login_window.grab_release()
                self._login_window.attributes("-topmost", False)
            except tk.TclError:
                pass
            self._login_window.destroy()
            self._login_window = None
        self.deiconify()
        try:
            self.state("zoomed")
        except tk.TclError:
            pass
        self.focus_force()

    def _open_users(self) -> None:
        if auth.allowed("can_manage_users"):
            from gui.users_window import UsersWindow
            UsersWindow(self, self._session)
        else:
            auth.deny("can_manage_users")

    def _refresh_permission_controls(self) -> None:
        """Show only toolbar actions available to the signed-in user."""
        users = getattr(self, "_users_button", None)
        backup = getattr(self, "_backup_button", None)
        restore = getattr(self, "_restore_button", None)
        if users is not None:
            users.grid() if auth.allowed("can_manage_users") else users.grid_remove()
        if backup is not None:
            backup.grid() if auth.allowed("can_backup") else backup.grid_remove()
        if restore is not None:
            can_restore = auth.allowed("can_backup") and auth.allowed("can_import_data")
            restore.grid() if can_restore else restore.grid_remove()

    def _select_landing_page(self) -> None:
        """Start every authenticated session on Overview when it is visible."""
        notebook = getattr(self, "_page_notebook", None)
        tab_ids = getattr(self, "_page_tab_ids", {})
        if notebook is None:
            return
        try:
            overview = tab_ids.get("page_overview")
            if overview and auth.page_allowed("page_overview"):
                notebook.select(overview)
                return
            for tab_id in notebook.tabs():
                if notebook.tab(tab_id, "state") != "hidden":
                    notebook.select(tab_id)
                    return
        except tk.TclError:
            pass

    def _shortcut_open_users(self, _event=None):
        if auth.allowed("can_manage_users"):
            self._open_users()
        return "break"

    def _shortcut_switch_user(self, _event=None):
        self._switch_user()
        return "break"

    def _add_shortcut_tip(self, widget, shortcut: str) -> None:
        """Show a small shortcut hint while the pointer rests on a toolbar button."""
        widget.bind("<Enter>", lambda _event, key=shortcut: self._schedule_shortcut_tip(widget, key), add="+")
        widget.bind("<Leave>", lambda _event: self._hide_shortcut_tip(), add="+")
        widget.bind("<ButtonPress>", lambda _event: self._hide_shortcut_tip(), add="+")

    def _schedule_shortcut_tip(self, widget, shortcut: str) -> None:
        self._hide_shortcut_tip()
        self._shortcut_tip_job = self.after(350, lambda: self._show_shortcut_tip(widget, shortcut))

    def _show_shortcut_tip(self, widget, shortcut: str) -> None:
        if not widget.winfo_exists():
            return
        tip = tk.Toplevel(self)
        tip.wm_overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(tip, text=f"Shortcut: {shortcut}", bg="#fffbe6", fg="#1f2937",
                 relief="solid", borderwidth=1, padx=7, pady=3,
                 font=("Segoe UI", 9)).pack()
        tip.geometry(f"+{widget.winfo_rootx()}+{widget.winfo_rooty() + widget.winfo_height() + 4}")
        self._shortcut_tip = tip

    def _hide_shortcut_tip(self) -> None:
        if self._shortcut_tip_job is not None:
            try:
                self.after_cancel(self._shortcut_tip_job)
            except tk.TclError:
                pass
            self._shortcut_tip_job = None
        if self._shortcut_tip is not None:
            try:
                self._shortcut_tip.destroy()
            except tk.TclError:
                pass
            self._shortcut_tip = None

    def _close_child_windows(self, _event=None):
        """Close the active ordinary Toplevel, preserving its close handler."""
        update = getattr(self, "_update_window", None)
        try:
            child = _event.widget.winfo_toplevel() if _event is not None else None
            if isinstance(child, tk.Toplevel) and child not in (update, getattr(self, "_login_window", None)):
                close_handler = child.protocol("WM_DELETE_WINDOW")
                if close_handler:
                    child.tk.eval(close_handler)
                else:
                    child.destroy()
        except (AttributeError, tk.TclError):
            pass
        return "break"

    def _finish_startup(self) -> None:
        """Build the full UI after the initial window has been painted."""
        if not self.winfo_exists() or self._startup_started:
            return
        self._startup_started = True
        self._startup_label.config(text="Loading application pages...")
        self.update_idletasks()
        # Written first so a start that never finishes is visible in converter.log (it used to leave no trace).
        logger.info("Planning v%s starting (data folder: %s)", APP_VERSION, APP_DATA_DIR)
        self._arm_startup_watchdog()
        try:
            self._build_ui()
        except Exception as exc:
            self._disarm_startup_watchdog()
            # A failure here used to leave the window on "Loading application pages..." for ever (the
            # traceback only went to Tk's callback handler, which an EXE has no console for).  Record it,
            # tell the user where to look, then re-raise so nothing is swallowed.
            self._report_startup_failure(exc)
            raise
        # One automatic backup per day, in the background (the Backup button stays for manual ones).
        threading.Thread(target=daily_backup, daemon=True).start()
        self._attach_log_handler()
        self._poll_log_queue()
        self._startup_label.destroy()
        self._disarm_startup_watchdog()
        # The line the packaged-EXE smoke test (ci/smoke_exe.py) waits for: proof that the loading screen was left.
        logger.info("Planning started: all pages built (v%s)", APP_VERSION)
        from utility.health import write_update_health_marker
        write_update_health_marker()          # only does anything while an update waits for it
        self._pages_built = True
        if self._session is None:
            self._show_update_failure_notice()
            self._check_for_updates()
        else:
            self._reveal_when_ready()

    def _show_update_failure_notice(self) -> None:
        """Tell the user when the last update was rolled back (the helper leaves a note, see utility/updater.py); shown once."""
        notice = consume_update_failure_notice()
        if notice:
            logger.warning("The last update was not installed: %s", notice.replace("\n", " "))
            messagebox.showwarning("Update not installed", notice, parent=self)

    # How long the pages may take to build before the program writes down where it is stuck.
    STARTUP_WATCHDOG_SECONDS = 25

    def _arm_startup_watchdog(self) -> None:
        """If building the pages takes longer than STARTUP_WATCHDOG_SECONDS, write the stack of every thread to
        logs/startup_hang.log (again every period, so two dumps show whether it is moving or stuck).

        A hung start has no window to read a log from, so the evidence goes to a file on disk that can be
        sent as it is.  The file only exists while a start is running and is deleted once the pages are
        built -- if it is still there, that start never finished.  Never raises: it is a diagnostic only.
        """
        self._hang_dump_file = None
        try:
            log_dir = APP_DATA_DIR / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            self._hang_dump_path = log_dir / "startup_hang.log"
            self._hang_dump_file = open(self._hang_dump_path, "w", encoding="utf-8")
            self._hang_dump_file.write(
                f"Planning v{APP_VERSION}: the pages were not built {self.STARTUP_WATCHDOG_SECONDS}s after the start.\n"
                "The stacks of all threads follow (the first 'most recent call first' block is the main thread).\n"
            )
            self._hang_dump_file.flush()
            faulthandler.dump_traceback_later(self.STARTUP_WATCHDOG_SECONDS, repeat=True, file=self._hang_dump_file)
        except (OSError, ValueError, RuntimeError) as exc:
            logger.warning("Startup watchdog could not be armed: %s", exc)
            self._hang_dump_file = None

    def _disarm_startup_watchdog(self) -> None:
        """Stop the watchdog and delete its file (a start that failed is already in converter.log)."""
        handle = getattr(self, "_hang_dump_file", None)
        if handle is None:
            return
        try:
            faulthandler.cancel_dump_traceback_later()
            handle.close()
            self._hang_dump_path.unlink(missing_ok=True)
        except (OSError, ValueError) as exc:
            logger.warning("Startup watchdog could not be cleaned up: %s", exc)
        finally:
            self._hang_dump_file = None

    def _report_startup_failure(self, exc: BaseException) -> None:
        """Log a failed page build with its traceback and replace the loading text with the reason."""
        logger.error("Planning could not build its pages", exc_info=(type(exc), exc, exc.__traceback__))
        log_file = APP_DATA_DIR / "logs" / "converter.log"
        text = (
            "Planning could not load its pages.\n\n"
            f"{type(exc).__name__}: {exc}\n\nDetails were written to:\n{log_file}"
        )
        try:
            self._startup_label.config(text=text, justify="center", wraplength=700)
            self.update_idletasks()
            messagebox.showerror("Planning", text, parent=self)
        except tk.TclError:
            pass  # the window is already being closed

    def _check_for_updates(self) -> None:
        """Check GitHub without delaying startup, then ask before updating."""
        check_for_updates_async(
            lambda release: post_to_ui(self, self._show_update_prompt, release, retry_for=5.0),
            logger=logger,
        )

    def _show_update_prompt(self, release: ReleaseInfo | None) -> None:
        """Ask about a newer release, or offer its page when automatic install is unavailable."""
        if release is None or not self.winfo_exists():
            return
        notes = release.notes[:800] + ("…" if len(release.notes) > 800 else "")
        if not getattr(sys, "frozen", False) or not release.installer_url:
            answer = messagebox.askyesno(
                "Planning update available",
                f"A new version of Planning is available.\n\n"
                f"Current version: {APP_VERSION}\nNew version: {release.version}\n\n"
                f"{notes}\n\n"
                "The automatic installer is available only in the installed Windows version.\n"
                "Open the release page to download the update?",
                parent=self,
            )
            if answer:
                try:
                    webbrowser.open(release.page_url)
                except Exception:  # noqa: BLE001 -- opening a browser must not break Planning
                    logger.warning("Could not open the Planning release page", exc_info=True)
            return
        answer = messagebox.askyesno(
            "Planning update available",
            f"A new version of Planning is available.\n\n"
            f"Current version: {APP_VERSION}\nNew version: {release.version}\n\n"
            f"{notes}\n\nDownload and install it now?",
            parent=self,
        )
        if answer:
            self._start_update(release)

    def _start_update(self, release: ReleaseInfo) -> None:
        """Show the "Updating Planning" window with a progress bar and download the installer in the background."""
        self._pending_update_version = release.version
        update_window = tk.Toplevel(self)
        self._update_window = update_window
        keep_window_on_top(update_window)
        update_window.title("Updating Planning")
        update_window.geometry("430x150")
        update_window.resizable(False, False)
        update_window.protocol("WM_DELETE_WINDOW", lambda: None)
        ttk.Label(update_window, text="Downloading Planning update…", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", padx=18, pady=(18, 8)
        )
        self._update_status = ttk.Label(update_window, text="Downloaded: 0%")
        self._update_status.pack(anchor="w", padx=18)
        self._update_progress_bar = ttk.Progressbar(update_window, mode="determinate", maximum=100)
        self._update_progress_bar.pack(fill="x", padx=18, pady=(8, 18))

        def worker() -> None:
            try:
                installer = download_installer(
                    release,
                    progress=lambda percent: post_to_ui(self, self._update_download_progress, percent),
                )
                post_to_ui(self, self._finish_update, installer)
            except Exception as exc:  # noqa: BLE001
                post_to_ui(self, lambda exc=exc: self._update_failed(str(exc)))

        import threading
        threading.Thread(target=worker, name="planning-update-download", daemon=True).start()

    def _update_download_progress(self, percent: int) -> None:
        if not getattr(self, "_update_window", None) or not self._update_window.winfo_exists():
            return
        percent = max(0, min(100, int(percent)))
        self._update_progress_bar["value"] = percent
        self._update_status.config(text=f"Downloaded: {percent}%")

    def _update_failed(self, error: str) -> None:
        if getattr(self, "_update_window", None) and self._update_window.winfo_exists():
            self._update_window.destroy()
        messagebox.showerror("Planning update", error, parent=self)

    def _finish_update(self, installer: Path) -> None:
        """After the download: run the installer into the application folder (install_update) and close the app so the update can replace it; shows an error if it fails."""
        try:
            self._update_status.config(text="Installing update…")
            self._update_progress_bar["value"] = 100
            self.update_idletasks()
            launch = install_update(
                installer,
                Path(sys.executable).resolve().parent,
                self._pending_update_version,
            )
            # Do not close until the helper has proved it is running: if antivirus or a Windows policy stops PowerShell or
            # the script, closing now would make the program simply disappear with nothing changed and nothing said.
            self._update_status.config(text="Starting the update… approve the Windows prompt if one appears.")
            self.update_idletasks()
            if not launch.wait_until_started(pump=self.update):
                launch.cancel()
                logger.error("Update: the helper did not start within %s s; the update was withdrawn (%s)", launch.timeout, launch.script_path)
                if getattr(self, "_update_window", None) and self._update_window.winfo_exists():
                    self._update_window.destroy()
                messagebox.showerror("Planning update", helper_not_started_message(launch), parent=self)
                return
            # self.destroy() alone stops mainloop() but does not guarantee
            # the OS process actually terminates -- if anything is still
            # holding a reference (a lingering thread, a live COM object
            # from the Outlook integration, etc.), Windows can leave this
            # process running in the background, still holding the exe/DLL
            # file locks the update script needs released. Force the process
            # to end so the helper can replace the executable immediately.
            self.destroy()
            os._exit(0)
        except Exception as exc:  # noqa: BLE001
            if getattr(self, "_update_window", None) and self._update_window.winfo_exists():
                self._update_window.destroy()
            messagebox.showerror("Planning update", str(exc), parent=self)

    # ------------------------------------------------------------------
    # Window / taskbar icon
    # ------------------------------------------------------------------

    def _set_window_icon(self) -> None:
        """
        Set the titlebar/taskbar icon from icon.ico.

        This is separate from the .exe's own icon (set via main.spec) —
        that only controls how the .exe file looks in Explorer/shortcuts.
        Without this call, the running window falls back to Tk's default
        feather icon regardless of what icon the .exe file has.
        """
        icon_path = _resource_path("icon.ico")
        if not icon_path.exists():
            logger.warning("icon.ico not found at %s — using default window icon", icon_path)
            return
        try:
            self.iconbitmap(str(icon_path))
        except tk.TclError as exc:
            logger.warning("Could not set window icon: %s", exc)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        """Build the whole UI: initialise the SQLite schema, create the notification bar
        and the main notebook, and add every page (Overview, Create, Ordine, Invoice,
        Situazione, Magazino Filato, Prezzi, Master Data, Log).

        Only the pages needed by the landing dashboard are imported here; the heavy
        order/conversion pages load their parser/export stacks the first time they are
        opened, which keeps startup fast.
        """
        # SQLite must be initialized before any tab tries to restore runtime
        # state. A clean installation has no database file yet, so every
        # schema used by the UI must exist before Situazione/DFM are created.
        marks = {"start": time.perf_counter()}          # step timings, written to converter.log once the pages are built
        from utility import situazione_db
        situazione_db.init_db()
        marks["database"] = time.perf_counter()

        # Only the pages needed for the landing dashboard are imported on the
        # critical startup path. Heavy order/conversion pages import their
        # parser/export stacks only when first opened.
        from gui.tabs.magazino_filato_tab import MagazinoFilatoTab
        from gui.tabs.overview_tab import OverviewTab
        from gui.tabs.prezzi_tab import PrezziTab
        from gui.tabs.situazione_tab import SituazioneTab

        marks["tab_imports"] = time.perf_counter()

        def startup_step(text: str) -> None:
            # Do not force a complete Tk layout pass while the page tree is
            # still being constructed.  Each update_idletasks() here walks
            # every widget already created; with the full notebook that turns
            # the progress messages into several expensive full redraws.
            # Tk will paint the last message as soon as _build_ui returns.
            self._startup_label.config(text=text)

        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=0)   # notification bar
        self.rowconfigure(1, weight=1)   # all application pages

        style = ttk.Style(self)
        # Use the same renderer that gives Situazione its reliable colored
        # headers, then modernize controls without changing the application's
        # existing light palette or the dedicated Treeview colors.
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure(
            "TButton",
            font=("Segoe UI", 9),
            padding=(12, 7),
            relief="flat",
            borderwidth=1,
            background="#f8fafc",
            foreground="#16324f",
            bordercolor="#b8c6d6",
            lightcolor="#b8c6d6",
            darkcolor="#b8c6d6",
        )
        style.map(
            "TButton",
            background=[
                ("pressed", "#cbd5e1"),
                ("active", "#e2e8f0"),
                ("disabled", "#eef2f6"),
                ("!active", "#f8fafc"),
            ],
            foreground=[("disabled", "#94a3b8"), ("!disabled", "#16324f")],
            relief=[("pressed", "sunken"), ("!pressed", "flat")],
        )
        style.configure(
            "TEntry",
            padding=(7, 5),
            relief="flat",
            borderwidth=1,
            fieldbackground="#ffffff",
            foreground="#1d2939",
            bordercolor="#b8c6d6",
            lightcolor="#b8c6d6",
            darkcolor="#b8c6d6",
        )
        style.map("TEntry", bordercolor=[("focus", "#5b9bd5")])
        # Keep the page tabs compact enough to remain visible on smaller
        # displays while preserving the normal Notebook tab appearance.
        style.configure("TNotebook.Tab", padding=(10, 5))
        # Distinct background for whichever tab is currently selected, so
        # it's obvious at a glance which tab is open. Only the background
        # is overridden — leaving foreground at its theme default avoids a
        # bug where forcing white text made the label invisible against
        # some themes' selected-tab rendering.
        style.map(
            "TNotebook.Tab",
            background=[("selected", "#1976D2"), ("!selected", "#D9E4EC")],
            foreground=[("selected", "#000000"), ("!selected", "#1F2937")],
        )

        notification_bar = ttk.Frame(self, padding=(12, 5))
        notification_bar.grid(row=0, column=0, sticky="ew")
        notification_bar.columnconfigure(0, weight=1)
        self._notification_button = ttk.Button(notification_bar, command=self._open_notifications, danger=False)
        self._notification_button.grid(row=0, column=1, sticky="e", padx=3)
        self._backup_button = ttk.Button(notification_bar, text="Backup", command=self._create_backup)
        self._backup_button.grid(row=0, column=2, padx=3)
        self._restore_button = ttk.Button(notification_bar, text="Restore", command=self._restore_backup)
        self._restore_button.grid(row=0, column=3, padx=3)
        if self._session is not None:
            self._users_button = ttk.Button(notification_bar, text="Users & Permissions", command=self._open_users)
            self._users_button.grid(row=0, column=4, padx=3)
            self._switch_user_button = ttk.Button(notification_bar, text="Switch User", command=self._switch_user)
            self._switch_user_button.grid(row=0, column=5, padx=3)
            self._add_shortcut_tip(self._users_button, "Ctrl+A")
            self._add_shortcut_tip(self._switch_user_button, "Ctrl+S")
            self.bind_all("<Control-KeyPress-a>", self._shortcut_open_users, add="+")
            self.bind_all("<Control-KeyPress-s>", self._shortcut_switch_user, add="+")
        self._refresh_permission_controls()
        style.configure("Notification.TButton", background="#b91c1c", foreground="white")
        style.map("Notification.TButton", background=[("active", "#991b1b")])
        self._refresh_notification_badge()

        # ── All pages use one normal tab bar. Data Elvy (the Elvy -> Delta article
        # mapping) lives inside Master Data and is built together with it. ──
        notebook = ttk.Notebook(self)
        notebook.grid(row=1, column=0, sticky="nsew", padx=12, pady=(4, 4))
        self._page_notebook = notebook

        # ── Deferred heavy pages ───────────────────────────────────────
        # Heavy parser/export tabs are represented by lightweight frames at
        # startup.  Their real widgets and dependencies are constructed only
        # when the operator opens the page.  This removes pandas/openpyxl/
        # pdfplumber work from the critical first-paint path without changing
        # any business logic inside the pages themselves.
        self._lazy_builders = {}

        # The page factories use ordinary import statements, not __import__("..."):
        # PyInstaller only bundles modules it can see in import statements, so a
        # page reachable through a string alone is missing from the installed exe
        # and stays blank there (it works from source, which hides the problem).
        def make_biglietti(parent):
            from gui.tabs.biglietti_tab import BigliettiTab
            tab = BigliettiTab(
                parent, self._prefs, self._save_prefs, logger,
                on_shared_cache_changed=self._on_shared_cache_changed,
                on_notification=self._add_notification,
                source_bar_factory=self._source_bar,
            )
            # The Show Orders workbook has a page of its own, fed by the Create page's state.
            self._show_orders_tab = tab.attach_show_orders_page(
                show_orders_placeholder, lambda: notebook.select(show_orders_placeholder),
            )
            self._lazy_builders.pop(str(show_orders_placeholder), None)
            return tab

        def make_kamal(parent):
            from gui.tabs.kamal_tab import KamalTab
            return KamalTab(parent, on_shared_cache_changed=self._on_shared_cache_changed,
                            source_bar_factory=self._source_bar,
                            machine_totals_provider=lambda: self._overview_tab.machine_totals_for_med())

        def make_ordine_med(parent):
            from gui.tabs.ordine_med_tab import OrdineMedTab
            return OrdineMedTab(
                parent, situazione_tab=self._situazione_tab, prefs=self._prefs,
                save_prefs=self._save_prefs, logger=logger,
                on_shared_cache_changed=self._on_shared_cache_changed,
                on_notification=self._add_notification,
                source_bar_factory=self._source_bar,
                machine_totals_provider=lambda: self._overview_tab.machine_totals_for_med(),
            )

        def make_settimana(parent):
            from gui.tabs.situazione_settimana_tab import SettimanaTab
            tab = SettimanaTab(parent, on_shared_cache_changed=self._on_shared_cache_changed)
            from gui.source_bar import attach_to_top
            attach_to_top(tab, self._source_bar(tab, "settimana"))
            return tab

        def make_master_data(parent):
            from gui.tabs.master_data_tab import MasterDataTab
            return MasterDataTab(
                parent, on_data_changed=self._refresh_notification_badge,
                prezzi_tab=self._prezzi_tab,
                extra_pages=[("Data Elvy", self._build_elvy_tab)],
            )

        def make_data_analysis(parent):
            from gui.tabs.data_analysis_tab import DataAnalysisTab
            return DataAnalysisTab(parent, open_page=self._open_page_by_name)

        def lazy_page(parent_book, text, builder):
            placeholder = ttk.Frame(parent_book)
            parent_book.add(placeholder, text=text)
            self._lazy_builders[str(placeholder)] = (placeholder, builder)
            return placeholder

        def build_into(placeholder, factory, attr_name):
            current = getattr(self, attr_name, None)
            if current is not None and current.winfo_exists():
                return current
            child = factory(placeholder)
            child.pack(fill="both", expand=True)
            setattr(self, attr_name, child)
            self._lazy_builders.pop(str(placeholder), None)
            return child

        # "Biglietti" (Excel + Word per customer) is one of the heaviest pages at startup.
        # "Shared Orders" is a page of its own, right after Overview, but it is driven by the
        # Biglietti page's state, so opening either one builds both (make_biglietti attaches
        # the Shared Orders page to its placeholder).
        def build_shared_orders(_placeholder):
            """Opening Shared Orders first builds the Biglietti page, which attaches this page
            to its own placeholder (make_biglietti)."""
            create = self._lazy_builders.get(str(biglietti_placeholder))
            if create is not None:
                create[1](create[0])
            return getattr(self, "_show_orders_tab", None)

        show_orders_placeholder = lazy_page(notebook, "Shared Orders", build_shared_orders)
        biglietti_placeholder = lazy_page(
            notebook,
            "Biglietti",
            lambda ph: build_into(
                ph,
                lambda parent: make_biglietti(parent),
                "_biglietti_tab",
            ),
        )

        # ── Ordine: lightweight parent, heavy children on demand ─────────
        ordine_parent = ttk.Frame(notebook)
        notebook.add(ordine_parent, text="Ordine")
        ordine_notebook = ttk.Notebook(ordine_parent)
        ordine_notebook.pack(fill="both", expand=True)

        po_tab = ttk.Frame(ordine_notebook)
        ordine_notebook.add(po_tab, text="Ordine Elvy")
        self._build_po_tab(po_tab)

        lazy_page(
            ordine_notebook,
            "Ordine Kamal",
            lambda ph: build_into(
                ph,
                lambda parent: make_kamal(parent),
                "_kamal_tab",
            ),
        )
        lazy_page(
            ordine_notebook,
            "Ordine Med",
            lambda ph: build_into(
                ph,
                lambda parent: make_ordine_med(parent),
                "_ordine_med_tab",
            ),
        )

        # ── Invoice: existing lightweight workflows stay eager ───────────
        startup_step("Loading Invoice pages...")
        invoice_parent = ttk.Frame(notebook)
        notebook.add(invoice_parent, text="Invoice")
        invoice_notebook = ttk.Notebook(invoice_parent)
        invoice_notebook.pack(fill="both", expand=True)

        bolla_tab = ttk.Frame(invoice_notebook)
        invoice_notebook.add(bolla_tab, text="Bolla Med")
        self._build_bolla_tab(bolla_tab)

        elvy_invoice_tab = ttk.Frame(invoice_notebook)
        invoice_notebook.add(elvy_invoice_tab, text="Invoice Elvy")
        self._build_elvy_invoice_tab(elvy_invoice_tab)

        # ── Situazione: core dashboard data is kept eager, but its DB restore
        # is scheduled after first paint (see SituazioneTab) ───────────────
        startup_step("Loading Situation pages...")
        situazione_parent = ttk.Frame(notebook)
        notebook.add(situazione_parent, text="Situazione")
        situazione_notebook = ttk.Notebook(situazione_parent)
        situazione_notebook.pack(fill="both", expand=True)

        self._situazione_tab = SituazioneTab(
            situazione_notebook, on_shared_cache_changed=self._on_shared_cache_changed,
            on_notification=self._add_notification,
            source_bar_factory=self._source_bar,
        )
        situazione_notebook.add(self._situazione_tab, text="Situazione Generale")

        settimana_placeholder = lazy_page(
            situazione_notebook,
            "Situazione Settimanale",
            lambda ph: build_into(
                ph,
                lambda parent: make_settimana(parent),
                "_settimana_tab",
            ),
        )

        # Ordine Med is linked to Situazione when it is first constructed.
        self._ordine_med_tab = None
        self._situazione_tab.ordine_med_tab = None

        self._magazino_tab = MagazinoFilatoTab(notebook, on_shared_cache_changed=self._on_shared_cache_changed)
        notebook.add(self._magazino_tab, text="Magazino Filato")

        startup_step("Loading Prices...")
        self._prezzi_tab = PrezziTab(
            notebook, on_shared_cache_changed=self._on_shared_cache_changed,
            on_notification=self._add_notification,
            on_notifications=self._add_notifications,
            source_bar_factory=self._source_bar,
        )
        notebook.add(self._prezzi_tab, text="Prezzi")

        lazy_page(
            notebook,
            "Master Data",
            lambda ph: build_into(
                ph,
                lambda parent: make_master_data(parent),
                "_master_data_tab",
            ),
        )

        self._data_analysis_placeholder = lazy_page(
            notebook,
            "Data Analysis",
            lambda ph: build_into(
                ph,
                lambda parent: make_data_analysis(parent),
                "_data_analysis_tab",
            ),
        )

        log_tab = ttk.Frame(notebook)
        notebook.add(log_tab, text="Log")
        self._build_log_area(log_tab)

        # Now that Magazino Filato exists, let Situazione auto-fill its
        # "Filato Disponibile" column from it.
        self._situazione_tab.magazino_tab = self._magazino_tab

        def _ensure_heavy_tabs() -> None:
            """Materialize only the heavy consumers required by a bulk sync."""
            lazy = self._lazy_builders.get(str(biglietti_placeholder))
            if lazy is not None:
                lazy[1](lazy[0])
            if getattr(self, "_overview_tab", None) is not None:
                self._overview_tab.biglietti_tab = getattr(self, "_biglietti_tab", None)
                self._overview_tab.settimana_tab = getattr(self, "_settimana_tab", None)

        def _start_background_schedules() -> None:
            """Keep the scheduled PG-X e-mail report running without opening the Create page.

            The report timer is started by the Create page's constructor, which is
            lazy now: until that page was opened the scheduled report would never
            fire. Only when a schedule is actually enabled is the page built (after
            first paint, still hidden); everyone else keeps the faster start.
            """
            if not pgx_schedule_enabled(self._prefs):
                return
            lazy = self._lazy_builders.get(str(biglietti_placeholder))
            if lazy is None:
                return
            try:
                lazy[1](lazy[0])
                if getattr(self, "_overview_tab", None) is not None:
                    self._overview_tab.biglietti_tab = getattr(self, "_biglietti_tab", None)
                logger.info("PG-X report schedule is enabled: Create page loaded in the background")
            except Exception:  # noqa: BLE001 -- a failure here must never stop the application starting
                logger.exception("Could not start the scheduled PG-X report")

        self.after(2500, _start_background_schedules)

        # ── Overview: built last since it reads from the tabs above, but
        # inserted first so it's the landing page.
        startup_step("Loading Overview...")
        self._overview_tab = OverviewTab(
            notebook,
            self._situazione_tab,
            self._magazino_tab,
            biglietti_tab=getattr(self, "_biglietti_tab", None),
            prezzi_tab=self._prezzi_tab,
            save_prefs=self._save_prefs,
            prefs=self._prefs,
            on_shared_cache_changed=self._on_shared_cache_changed,
            settimana_tab=getattr(self, "_settimana_tab", None),
            ensure_heavy_tabs=_ensure_heavy_tabs,
            on_data_synced=self._run_data_analysis_after_sync,
        )
        notebook.insert(0, self._overview_tab, text="📊 Overview")
        from gui.source_bar import attach_to_top
        attach_to_top(self._overview_tab, self._source_bar(self._overview_tab, "overview"))
        # make every path store agree (a file uploaded on one page is then known to all of them)
        self.after(1500, lambda: source_hub.reconcile_paths())
        # Restore the two analysis pages from SQLite shortly after the window
        # is painted; no new upload is required to rebuild them.
        self.after(2500, self._build_saved_analysis_pages)

        # Machine Timeline: OrgaTEX-style Gantt of the dyeing machines (built from
        # Copertura + Situazione + the Produzione colours). Clicking a machine name
        # opens the same table as the Overview's machine cards.
        from gui.tabs.machine_timeline_tab import MachineTimelineTab
        self._timeline_tab = MachineTimelineTab(
            notebook, self._situazione_tab,
            open_machine_schedule=lambda machine, schedule: self._overview_tab._open_machine_schedule(machine, schedule),
        )
        notebook.insert(1, self._timeline_tab, text="🕒 Machine Timeline")
        timeline_source_bar = self._source_bar(
            self._timeline_tab._file_area, "timeline", button_width=9,
        )
        self._timeline_tab.set_source_bar(timeline_source_bar)
        self._page_tab_ids = {
            "page_overview": str(self._overview_tab),
            "page_machine_timeline": str(self._timeline_tab),
        }
        page_names = {
            "Shared Orders": "page_shared_orders",
            "Biglietti": "page_biglietti",
            "Ordine": "page_ordine",
            "Invoice": "page_invoice",
            "Situazione": "page_situazione",
            "Magazino Filato": "page_magazino",
            "Prezzi": "page_prezzi",
            "Master Data": "page_master_data",
            "Data Analysis": "page_data_analysis",
            "Log": "page_log",
        }
        for tab_id in notebook.tabs():
            label = str(notebook.tab(tab_id, "text")).replace("📊", "").replace("🕒", "").strip()
            key = page_names.get(label)
            if key:
                self._page_tab_ids[key] = str(tab_id)
        self._apply_page_visibility()

        def _on_any_tab_changed(_event=None) -> None:
            """When a tab is selected, build its page if it was left lazy (heavy pages are created on first visit, not at startup) and give it focus."""
            # Materialize only the page the operator actually selected.
            # Building a page may import pandas/openpyxl/pdfplumber and may
            # restore caches, so none of that belongs on the first-paint path.
            widget = getattr(_event, "widget", notebook)
            try:
                selected = widget.select()
                lazy = self._lazy_builders.get(selected)
                if lazy is not None:
                    placeholder, builder = lazy
                    child = builder(placeholder)
                    if child is not None:
                        # builder() already packs the real child.
                        self._lazy_builders.pop(selected, None)
            except Exception as exc:
                logger.exception("Could not lazy-load selected page: %s", exc)

            try:
                if notebook.select() == str(situazione_parent) and situazione_notebook.select() == str(self._situazione_tab):
                    self._situazione_tab.on_shown()
            except tk.TclError:
                pass
            try:
                selected_child = situazione_notebook.select()
                if selected_child and selected_child == str(settimana_placeholder):
                    child = getattr(self, "_settimana_tab", None)
                    if child is not None:
                        child.on_shown()
            except tk.TclError:
                pass
            try:
                if notebook.select() == str(self._timeline_tab):
                    self._timeline_tab.on_shown()
            except tk.TclError:
                pass
            try:
                if notebook.select() == str(self._overview_tab):
                    self._overview_tab.on_shown()
            except tk.TclError:
                pass
            changed_notebook = getattr(_event, "widget", notebook)
            self.after_idle(self._focus_page_text_input, changed_notebook)

        def bind_notebook_events(parent) -> None:
            for child in parent.winfo_children():
                if isinstance(child, ttk.Notebook):
                    child.bind("<<NotebookTabChanged>>", _on_any_tab_changed, add="+")
                bind_notebook_events(child)

        bind_notebook_events(self)
        _on_any_tab_changed()
        self._restore_saved_paths()
        marks["end"] = time.perf_counter()
        # Where the start-up time goes (the log of one real installation showed 4-11 s): read this line in converter.log.
        logger.info(
            "Startup timing: database %.2f s | page imports %.2f s | widgets %.2f s | total %.2f s",
            marks["database"] - marks["start"], marks["tab_imports"] - marks["database"],
            marks["end"] - marks["tab_imports"], marks["end"] - marks["start"],
        )

    def _apply_page_visibility(self) -> None:
        """Hide top-level pages the signed-in user is not allowed to see."""
        notebook = getattr(self, "_page_notebook", None)
        tab_ids = getattr(self, "_page_tab_ids", {})
        if notebook is None:
            return
        visible = []
        for permission, tab_id in tab_ids.items():
            try:
                state = "normal" if auth.page_allowed(permission) else "hidden"
                notebook.tab(tab_id, state=state)
                if state == "normal":
                    visible.append(tab_id)
            except tk.TclError:
                continue
        try:
            if visible and str(notebook.select()) not in visible:
                notebook.select(visible[0])
        except tk.TclError:
            pass

    def _open_page_by_name(self, name: str) -> bool:
        """Select the page called *name*, opening the notebooks around it (nested pages included).

        Returns False when no page has that name.  Used by Data Analysis to jump to the page a finding is about.
        """
        wanted = str(name).strip().casefold()
        page_keys = {
            "overview": "page_overview", "machine timeline": "page_machine_timeline",
            "shared orders": "page_shared_orders", "biglietti": "page_biglietti",
            "ordine": "page_ordine", "invoice": "page_invoice", "situazione": "page_situazione",
            "magazino filato": "page_magazino", "prezzi": "page_prezzi",
            "master data": "page_master_data", "data analysis": "page_data_analysis", "log": "page_log",
        }
        permission = page_keys.get(wanted.replace("📊", "").replace("🕒", "").strip())
        if permission and not auth.page_allowed(permission):
            messagebox.showwarning("Not allowed", "You do not have permission to open this page.", parent=self)
            return False

        def search(widget) -> list[tuple[ttk.Notebook, str]] | None:
            if isinstance(widget, ttk.Notebook):
                for tab_id in widget.tabs():
                    if str(widget.tab(tab_id, "text")).strip().casefold() == wanted:
                        return [(widget, tab_id)]
                    try:
                        inner = search(widget.nametowidget(tab_id))
                    except (KeyError, tk.TclError):
                        inner = None
                    if inner:
                        return [(widget, tab_id)] + inner
                return None
            for child in widget.winfo_children():
                found = search(child)
                if found:
                    return found
            return None

        path = search(self)
        if not path:
            return False
        for book, tab_id in path:
            book.select(tab_id)
        return True

    def _run_data_analysis_after_sync(self) -> None:
        """Build Data Analysis lazily and start it after Overview finishes syncing sources."""
        try:
            if getattr(self, "_timeline_tab", None) is not None:
                self._timeline_tab.resume_time()
            placeholder = self._data_analysis_placeholder
            lazy = self._lazy_builders.get(str(placeholder))
            if lazy is not None:
                lazy[1](lazy[0])
            tab = getattr(self, "_data_analysis_tab", None)
            if tab is not None and tab.winfo_exists():
                tab.start()
        except Exception:  # noqa: BLE001 -- auto-analysis must not break a completed upload
            logger.exception("Could not auto-run Data Analysis after Overview synchronization")

    def _build_saved_analysis_pages(self) -> None:
        """Refresh Timeline and run Data Analysis from persisted source snapshots on startup."""
        try:
            if getattr(self, "_timeline_tab", None) is not None:
                self._timeline_tab.refresh_data(force=True)
            from utility import situazione_db as db
            saved_production = db.get_upload("data_prod")
            if saved_production and saved_production.get("status") in {"ok", "success", ""}:
                self._run_data_analysis_after_sync()
        except Exception:  # noqa: BLE001
            logger.exception("Could not rebuild analysis pages from SQLite at startup")

    def _focus_page_text_input(self, notebook: ttk.Notebook) -> None:
        """Place the caret in the first editable input on the active page."""
        try:
            target = _search_text_input(notebook) or _first_text_input(notebook)
            if target is None or not target.winfo_exists() or not target.winfo_ismapped():
                return
            target.focus_set()
            if target.winfo_class() in {"TEntry", "Entry"}:
                target.icursor(tk.END)
        except tk.TclError:
            pass

    def _focus_toplevel_search(self, event) -> None:
        """Give a newly opened lookup window's Search field keyboard focus."""
        window = event.widget
        if not isinstance(window, tk.Toplevel) or getattr(window, "_search_focus_scheduled", False):
            return
        window._search_focus_scheduled = True

        def focus_search() -> None:
            try:
                target = _search_text_input(window)
                if target is not None and target.winfo_exists() and target.winfo_ismapped():
                    target.focus_force()
                    target.icursor(tk.END)
            except tk.TclError:
                pass

        self.after_idle(focus_search)
        self.after(75, focus_search)

    # ── Shared files: ONE upload route for every page's source bar ─────────────
    def _source_bar(self, parent, page_key: str, *, button_width: int = 11) -> SourceBar:
        """The row of upload buttons for the files *page_key* needs (see utility.source_hub.PAGE_SOURCES)."""
        return SourceBar(
            parent, source_hub.PAGE_SOURCES[page_key], self.upload_source,
            title_number=2 if page_key in {"ordine_elvy", "ordine_med", "ordine_kamal"} else None,
            button_width=button_width,
        )

    def _upload_in_progress(self, key: str) -> bool:
        """Whether the loader that was handed *key*'s file is still reading it."""
        st = getattr(self, "_situazione_tab", None)
        try:
            if key in ("wincoint", "dfm", "copertura", "uscita", "qualita", "produzione"):
                row = st.source_rows["data_prod" if key == "produzione" else key]
                return "Importing" in row.status_var.get()
            if key == "articoli":
                return "Importing" in st.codes_row.status_var.get()
            if key == "listini":
                return bool(self._prezzi_tab._uploading) or "Importing" in st.listini_row.status_var.get()
            if key == "magazino":
                return bool(self._magazino_tab._uploading)
            if key == "lotti":
                return bool(getattr(self._magazino_tab, "_lotti_uploading", False))
            if key == "densita":
                return key in getattr(self, "_densita_running", set())
        except Exception:  # noqa: BLE001
            logger.debug("Status check failed", exc_info=True)
            return False
        return False

    def _upload_status_text(self, key: str) -> str:
        st = getattr(self, "_situazione_tab", None)
        try:
            if key in ("wincoint", "dfm", "copertura", "uscita", "qualita", "produzione"):
                return st.source_rows["data_prod" if key == "produzione" else key].status_var.get()
            if key == "articoli":
                return st.codes_row.status_var.get()
            if key == "listini":
                return self._prezzi_tab.status_var.get()
            if key == "magazino":
                return self._magazino_tab.status_var.get()
            if key == "lotti":
                return self._magazino_tab.lotti_status_var.get()
        except Exception:  # noqa: BLE001
            logger.debug("Status text could not be read", exc_info=True)
            return ""
        return ""

    def upload_source(self, key: str, path: str) -> None:
        """Read *path* as the shared file *key* and make every page see it.

        The file goes to the loader that owns that kind of file (Situazione for its sources
        and Articoli, Prezzi for Listini, Magazino Filato for Magazino and Lotto, the density
        reader for Densità); each of them stores the data in SQLite.  When it has finished,
        the path is written to every path store and all pages are told to re-read.
        """
        st = self._situazione_tab
        if key in ("wincoint", "dfm", "copertura", "uscita", "qualita"):
            st._queue_handle_upload(key, path)
        elif key == "produzione":
            st._queue_handle_upload("data_prod", path)
        elif key == "articoli":
            st._queue_codes_upload("codes", path)
        elif key == "listini":
            self._prezzi_tab._load_path(path, save_cache=True, force=True)
        elif key == "magazino":
            self._magazino_tab._on_upload_magazino(path)
        elif key == "lotti":
            self._magazino_tab._on_upload_lotti(path)
        elif key == "densita":
            self._upload_densita(path)
        elif key == "data_biglietti":
            # only a path: the file is read when a conversion runs, so remember it for every page now
            source_hub.mirror_path(key, path)
        else:
            raise ValueError(f"Unknown source: {key}")
        self._finish_upload_when_done(key, path, datetime.now())

    def _upload_densita(self, path: str) -> None:
        import threading
        running = self.__dict__.setdefault("_densita_running", set())
        running.add("densita")
        result: dict = {}

        def worker():
            try:
                result["rows"], result["errors"] = source_hub.save_densita(path)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Densita upload failed")
                result["rows"], result["errors"] = 0, [str(exc)]

            def done():
                running.discard("densita")
                if not result["rows"]:
                    messagebox.showerror("Densità", "\n".join(result["errors"]) or "No density rows found.")
                else:
                    logger.info("Densità: %d rows loaded from %s", result["rows"], os.path.basename(path))

            post_to_ui(self, done)

        threading.Thread(target=worker, daemon=True, name="planning-densita").start()

    def _finish_upload_when_done(self, key: str, path: str, started: datetime) -> None:
        """Poll until the loader has finished, then mirror the path everywhere and refresh all pages."""
        def poll() -> None:
            waited = (datetime.now() - started).total_seconds()
            if waited < 1.0 or (self._upload_in_progress(key) and waited < 600):
                self.after(300, poll)
                return
            status = self._upload_status_text(key)
            failed = status.startswith("❌") or not source_hub.is_ready(key)
            if not failed:
                # A Produzione folder is already normalized by Situazione and its
                # shared cache contains both the merged file and the original
                # folder.  Mirroring the dialog's original directory here would
                # overwrite that cache with a directory as ``source_path`` and
                # lose the folder link used by Overview's Upload PRODUZIONE Folder.
                if not (key == "produzione" and os.path.isdir(path)):
                    source_hub.mirror_path(key, path)
                self._on_shared_cache_changed()
            else:
                logger.warning("Upload of %s (%s) did not complete: %s", key, os.path.basename(path), status or "not stored")
                messagebox.showwarning(
                    source_hub.long_name(key),
                    f"{os.path.basename(path)} could not be read as {source_hub.button_text(key)}.\n\n{status}".strip(),
                )
            for bar in list(SourceBar._instances):
                bar._busy.discard(key)
            SourceBar.refresh_all()
        self.after(300, poll)

    def _on_shared_cache_changed(self) -> None:
        """Coalesce shared-source notifications into one refresh pass.

        Several uploads can trigger the same callback in quick succession;
        rebuilding every consumer for each event wastes work and causes UI
        churn. A short Tk debounce keeps the existing sync behavior intact.
        """
        try:
            if self._shared_refresh_after_id is not None:
                self.after_cancel(self._shared_refresh_after_id)
        except tk.TclError:
            self._shared_refresh_after_id = None
        self._shared_refresh_after_id = self.after(75, self._refresh_shared_cache_changed_now)

    def _refresh_shared_cache_changed_now(self) -> None:
        """Tell every page that depends on the shared data (Magazino status, Situazione, weekly, Kamal ...) to re-read it after a shared source changed."""
        self._shared_refresh_after_id = None
        self._refresh_magazino_status()
        SourceBar.refresh_all()
        if getattr(self, "_overview_tab", None) is not None:
            self._overview_tab.refresh_produzione_path()
        try:
            self._prezzi_tab.sync_shared_listini()
        except Exception:  # noqa: BLE001
            logger.debug("Prezzi sync failed", exc_info=True)
        if getattr(self, "_biglietti_tab", None):
            self._biglietti_tab.sync_shared_sources()
        if getattr(self, "_timeline_tab", None):
            self._timeline_tab.refresh_data()
        # Ordine Elvy keeps its own copy of the Magazino path: follow the shared one
        shared_magazino = source_hub.stored_path("magazino")
        if shared_magazino and os.path.isfile(shared_magazino) and str(getattr(self, "_po_raw_yarn_path", "")) != shared_magazino:
            self._po_raw_yarn_path = Path(shared_magazino)
            self._save_prefs(po_raw_yarn_path=shared_magazino)
        if hasattr(self, "_situazione_tab"):
            self._situazione_tab.sync_shared_async()
            if hasattr(self._situazione_tab, "sync_remaining_shared_sources"):
                self._situazione_tab.sync_remaining_shared_sources()
        if getattr(self, "_settimana_tab", None):
            self._settimana_tab.sync_shared_async()
        if getattr(self, "_kamal_tab", None):
            self._kamal_tab.sync_shared_dfm()
            self._kamal_tab.sync_shared_magazino()
            self._kamal_tab.sync_shared_lotti()
        if getattr(self, "_ordine_med_tab", None):
            self._ordine_med_tab.sync_shared_magazino()
            self._ordine_med_tab.sync_shared_densita()
        if getattr(self, "_magazino_tab", None):
            self._magazino_tab.sync_shared_async()
            self._magazino_tab.sync_shared_lotti_async()
        if getattr(self, "_situazione_tab", None):
            self._situazione_tab.refresh_prezzo_densita()
            # Best-effort: Magazino/LOTTI syncs above run in worker threads,
            # so this may still see slightly-stale data the first time --
            # it'll catch up on the next Situazione refresh regardless.
            self.after(500, self._situazione_tab.refresh_raw_yarn_match_async)

    def _add_notification(self, key: str, title: str, message: str, page: str, severity: str = "medium",
                          partita_colore: str = "", ordine="", riga="") -> None:
        def add_now():
            try:
                notifications.add(key, title, message, page, severity, partita_colore=partita_colore,
                                  ordine=ordine, riga=riga)
            except notifications.NotificationStoreError as exc:
                logger.warning("Notification %r was not saved: %s", key, exc)
            self._refresh_notification_badge()
        post_to_ui(self, add_now)

    def _add_notifications(self, entries: list[dict]) -> None:
        def add_now():
            try:
                notifications.add_many(entries)
            except notifications.NotificationStoreError as exc:
                logger.warning("%d notification(s) were not saved: %s", len(entries), exc)
            self._refresh_notification_badge()
        post_to_ui(self, add_now)

    def _refresh_notification_badge(self) -> None:
        if not hasattr(self, "_notification_button"):
            return
        count = len(notifications.list_open())
        self._notification_button.configure(
            text=f"🔔 Notifications ({count})" if count else "🔔 Notifications",
            danger=bool(count),
        )

    def _open_notifications(self) -> None:
        """Open the Notifications window (see gui/notifications_window.py)."""
        NotificationsWindow(
            self,
            get_situation_tab=lambda: getattr(self, "_situazione_tab", None),
            on_changed=self._refresh_notification_badge,
        )

    @auth.requires("can_backup")
    def _create_backup(self) -> None:
        """Ask where to save and create a backup ZIP of the settings and cached data."""
        from utility.backup import BACKUP_PREFIX

        backup_dir = BACKUP_DIR
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_name = f"{BACKUP_PREFIX}_{datetime.now():%Y%m%d_%H%M%S}.zip"
        path = filedialog.asksaveasfilename(
            title="Create Planning Backup", defaultextension=".zip",
            filetypes=[("Planning backup", "*.zip")], initialdir=backup_dir,
            initialfile=backup_name,
        )
        if not path:
            return
        try:
            create_backup(path)
            messagebox.showinfo("Backup", f"Backup created successfully:\n{path}", parent=self)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Backup failed", str(exc), parent=self)

    @auth.requires("can_backup", "can_import_data")
    def _restore_backup(self) -> None:
        """Restore a backup ZIP chosen by the user after a confirmation (current settings and caches may be replaced)."""
        path = filedialog.askopenfilename(
            title="Restore Planning Backup", filetypes=[("Planning backup", "*.zip")],
            initialdir=str(BACKUP_DIR) if BACKUP_DIR.is_dir() else None,   # opens on the backups folder
        )
        if not path:
            return
        if not messagebox.askyesno("Confirm Restore", "Restore this backup? Current settings and cached data may be replaced.", parent=self):
            return
        try:
            count = restore_backup(path)
            notifications.add("system-backup-restored", "Backup restored", f"Restored {count} file(s). Restart the program to reload all data.", "System", "medium")
            self._refresh_notification_badge()
            messagebox.showinfo("Restore", f"Restored {count} file(s). Please restart the program.", parent=self)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Restore failed", str(exc), parent=self)

    def _refresh_magazino_status(self) -> None:
        cache = load_magazino_cache()
        source_path = cache.get("source_path", "")
        if source_path and Path(source_path).is_file():
            current_path = getattr(self, "_po_raw_yarn_path", None)
            if current_path is None or str(current_path) != str(source_path):
                self._po_raw_yarn_path = Path(source_path)
                self._po_lbl_raw_yarn.config(text=str(self._po_raw_yarn_path), foreground="black")
                self._save_prefs(
                    po_raw_yarn_path=str(self._po_raw_yarn_path),
                    po_last_dir=str(self._po_raw_yarn_path.parent),
                )



    # ------------------------------------------------------------------
    # Elvy tab — Article No (Elvy) -> Articolo Delta mapping
    # ------------------------------------------------------------------

    def _build_elvy_tab(self, parent: ttk.Frame) -> None:
        """
        This tab manages data specific to Elvy orders only: a lookup table
        matching Elvy's own "Article No" (the same value already extracted
        as Article No on the Purchase Orders tab) to the equivalent
        internal Delta article code. It does not affect Bolla data at all.

        Every time Purchase Orders are converted, each row's Article No is
        looked up here and the result is written into a new "Articolo
        Delta" column — like a merge/VLOOKUP by Article No. Rows with no
        matching entry are left blank in that column.
        """
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)

        info = ttk.Label(
            parent,
            text="Elvy-specific data. Map each Elvy Article No to its equivalent "
                 "Delta article code here. When converting Purchase Orders, every "
                 "row's Article No is looked up in this table and the match is "
                 "written into a new \"Articolo Delta\" column — rows with no "
                 "match are left blank.",
            foreground="grey", anchor="w", wraplength=720, justify="left",
        )
        info.grid(row=0, column=0, sticky="ew", padx=4, pady=(4, 8))

        # ── Add / update entry ──────────────────────────────────────────
        entry_frame = ttk.LabelFrame(parent, text="Add / Update Mapping", padding=8)
        entry_frame.grid(row=1, column=0, sticky="ew", padx=4, pady=(4, 4))
        entry_frame.columnconfigure(1, weight=1)
        entry_frame.columnconfigure(3, weight=1)

        ttk.Label(entry_frame, text="Article No (Articolo Elvy):").grid(
            row=0, column=0, sticky="w", padx=(0, 6), pady=4
        )
        self._elvy_entry_elvy = ttk.Entry(entry_frame)
        self._elvy_entry_elvy.grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=4)

        ttk.Label(entry_frame, text="Articolo Delta:").grid(
            row=0, column=2, sticky="w", padx=(0, 6), pady=4
        )
        self._elvy_entry_delta = ttk.Entry(entry_frame)
        self._elvy_entry_delta.grid(row=0, column=3, sticky="ew", padx=(0, 12), pady=4)

        action_row = ttk.Frame(entry_frame)
        action_row.grid(row=1, column=0, columnspan=4, sticky="e", pady=(6, 0))
        ttk.Button(
            action_row, text="💾  Save", command=self._on_elvy_save, width=10
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            action_row, text="✏  Edit Selected", command=self._on_elvy_edit
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            action_row, text="🗑  Delete Selected", command=self._on_elvy_delete
        ).pack(side="left")

        # ── Saved mappings table ─────────────────────────────────────────
        table_frame = ttk.LabelFrame(parent, text="Saved Mappings", padding=8)
        table_frame.grid(row=2, column=0, sticky="nsew", padx=4, pady=(4, 4))
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)

        self._elvy_tree = ttk.Treeview(
            table_frame,
            columns=("elvy", "delta"),
            show="headings",
            selectmode="browse",
        )
        self._elvy_tree.heading("elvy", text="Article No (Articolo Elvy)",
                                 command=lambda: self._on_elvy_sort("elvy"))
        self._elvy_tree.heading("delta", text="Articolo Delta",
                                 command=lambda: self._on_elvy_sort("delta"))
        self._elvy_tree.column("elvy", width=260, anchor="w")
        self._elvy_tree.column("delta", width=260, anchor="w")
        self._elvy_tree.tag_configure("oddrow", background="#FFFFFF")
        self._elvy_tree.tag_configure("evenrow", background="#EAF1FB")
        self._elvy_tree.grid(row=0, column=0, sticky="nsew")

        # Which column the table is currently sorted by, and whether
        # ascending or descending — toggled by _on_elvy_sort on each click.
        self._elvy_sort_column: str = "elvy"
        self._elvy_sort_reverse: bool = False

        tree_scroll = ttk.Scrollbar(table_frame, command=self._elvy_tree.yview)
        tree_scroll.grid(row=0, column=1, sticky="ns")
        self._elvy_tree.configure(yscrollcommand=tree_scroll.set)

        # Tracks the original Article No of the row being edited (if any),
        # so Save can detect a renamed key and remove the old entry instead
        # of leaving a stale duplicate behind.
        self._elvy_editing_key: str | None = None

        self._refresh_elvy_tree()

    # ------------------------------------------------------------------
    # Elvy mapping table handlers
    # ------------------------------------------------------------------

    def _refresh_elvy_tree(self) -> None:
        """Reload the mapping from disk and repopulate the table, sorted by
        whichever column/direction was last clicked, with zebra striping."""
        from parsers.elvy_mapping import load_elvy_mapping
        for item in self._elvy_tree.get_children():
            self._elvy_tree.delete(item)
        mapping = load_elvy_mapping()

        key_index = 0 if self._elvy_sort_column == "elvy" else 1
        items = sorted(
            mapping.items(),
            key=lambda kv: kv[key_index].lower(),
            reverse=self._elvy_sort_reverse,
        )
        for i, (elvy_code, delta_code) in enumerate(items):
            tag = "evenrow" if i % 2 == 0 else "oddrow"
            self._elvy_tree.insert("", "end", values=(elvy_code, delta_code), tags=(tag,))

    def _on_elvy_sort(self, column: str) -> None:
        """Column header clicked: sort by it ascending, or flip direction
        if it's already the active sort column."""
        if self._elvy_sort_column == column:
            self._elvy_sort_reverse = not self._elvy_sort_reverse
        else:
            self._elvy_sort_column = column
            self._elvy_sort_reverse = False
        self._refresh_elvy_tree()

    def _on_elvy_save(self) -> None:
        """Save the Articolo Elvy -> Articolo Delta mapping entered in the form (the Elvy code is required) and refresh the mapping table."""
        from parsers.elvy_mapping import add_elvy_mapping, delete_elvy_mapping
        elvy_code = self._elvy_entry_elvy.get().strip()
        delta_code = self._elvy_entry_delta.get().strip()

        if not elvy_code:
            messagebox.showwarning(
                "Missing Article No", "Please enter an Article No (Articolo Elvy)."
            )
            return

        # If editing an existing row and the Article No (key) was changed,
        # remove the old entry first so it isn't left behind as a duplicate.
        if self._elvy_editing_key and self._elvy_editing_key != elvy_code:
            delete_elvy_mapping(self._elvy_editing_key)

        add_elvy_mapping(elvy_code, delta_code)
        logger.info("Elvy mapping saved: %s -> %s", elvy_code, delta_code)
        self._elvy_editing_key = None
        self._elvy_entry_elvy.delete(0, "end")
        self._elvy_entry_delta.delete(0, "end")
        self._refresh_elvy_tree()

    def _on_elvy_edit(self) -> None:
        """Load the selected row's values into the entry fields for editing.
        Pressing Save afterwards updates that same row (even if the Article
        No itself is changed — see _on_elvy_save)."""
        selection = self._elvy_tree.selection()
        if not selection:
            messagebox.showinfo("No Selection", "Select a row in the table first.")
            return
        elvy_code, delta_code = self._elvy_tree.item(selection[0], "values")
        self._elvy_editing_key = elvy_code
        self._elvy_entry_elvy.delete(0, "end")
        self._elvy_entry_elvy.insert(0, elvy_code)
        self._elvy_entry_delta.delete(0, "end")
        self._elvy_entry_delta.insert(0, delta_code)

    def _on_elvy_delete(self) -> None:
        from parsers.elvy_mapping import delete_elvy_mapping
        selection = self._elvy_tree.selection()
        if not selection:
            messagebox.showinfo("No Selection", "Select a row in the table first.")
            return
        elvy_code = self._elvy_tree.item(selection[0], "values")[0]
        delete_elvy_mapping(elvy_code)
        logger.info("Elvy mapping deleted: %s", elvy_code)
        self._refresh_elvy_tree()

    # ------------------------------------------------------------------
    # Shared log area
    # ------------------------------------------------------------------

    def _build_log_area(self, parent: ttk.Frame) -> None:
        """Build the Log page: a read-only text area showing the application's activity log."""
        log_frame = ttk.LabelFrame(parent, text="Application activity", padding=8)
        log_frame.pack(fill="both", expand=True, padx=10, pady=10)
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(0, weight=1)
        self._log_frame = log_frame
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)

        self._log_text = tk.Text(
            log_frame,
            state="disabled",
            wrap="word",
            font=("Courier New", 8),
            bg="#1e1e1e",
            fg="#d4d4d4",
            insertbackground="white",
            relief="flat",
            height=24,
        )
        self._log_text.grid(row=0, column=0, sticky="nsew")

        log_scroll = ttk.Scrollbar(log_frame, command=self._log_text.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self._log_text.configure(yscrollcommand=log_scroll.set)
        self._log_text.tag_configure("INFO", foreground="#4FC1FF")
        self._log_text.tag_configure("WARNING", foreground="#FFD700")
        self._log_text.tag_configure("ERROR", foreground="#F44747")
        self._log_text.tag_configure("DEBUG", foreground="#858585")

    # ------------------------------------------------------------------
    # Settings persistence
    # ------------------------------------------------------------------

    def _save_prefs(self, **kwargs: object) -> None:
        """
        Update one or more keys in self._prefs and persist immediately.
        A value of None removes that key (so a stale remembered path
        doesn't linger once the person switches from folder to single-PDF
        mode or vice versa).
        """
        for key, value in kwargs.items():
            if value is None:
                self._prefs.pop(key, None)
            else:
                self._prefs[key] = value
        save_settings(self._prefs)

    def _restore_saved_paths(self) -> None:
        """
        Re-populate the PDF/folder/output selections on all three
        conversion tabs from what was last used, so the person doesn't
        have to reselect the same paths every session. Silently skips any
        remembered path that no longer exists on disk (moved/deleted/on
        an unavailable drive) rather than pointing at a dead path.
        """
        tabs = (
            ("po", self._po_lbl_pdf_path, self._po_lbl_folder_path, self._po_lbl_output_path),
            ("bolla", self._bolla_lbl_pdf_path, self._bolla_lbl_folder_path, self._bolla_lbl_output_path),
            ("einv", self._einv_lbl_pdf_path, self._einv_lbl_folder_path, self._einv_lbl_output_path),
        )
        for prefix, lbl_pdf, lbl_folder, lbl_output in tabs:
            pdf_str = self._prefs.get(f"{prefix}_pdf_path")
            if pdf_str and Path(pdf_str).is_file():
                setattr(self, f"_{prefix}_pdf_path", Path(pdf_str))
                lbl_pdf.config(text=pdf_str, foreground="black")

            folder_str = self._prefs.get(f"{prefix}_folder_path")
            if folder_str and Path(folder_str).is_dir():
                setattr(self, f"_{prefix}_folder_path", Path(folder_str))
                lbl_folder.config(text=folder_str, foreground="black")

            output_str = self._prefs.get(f"{prefix}_output_dir")
            if output_str and Path(output_str).is_dir():
                setattr(self, f"_{prefix}_output_dir", Path(output_str))
                lbl_output.config(text=output_str, foreground="black")

        # Magazino may be selected from Ordine ELVY, Ordine Kamal, or
        # Magazino Filato. Prefer the page preference, then use the shared
        # cache so a file selected in another page is restored here too.
        raw_yarn_str = self._prefs.get("po_raw_yarn_path", "")
        if not (raw_yarn_str and Path(raw_yarn_str).is_file()):
            raw_yarn_str = load_magazino_cache().get("source_path", "")
        if raw_yarn_str and Path(raw_yarn_str).is_file():
            self._po_raw_yarn_path = Path(raw_yarn_str)
            self._po_lbl_raw_yarn.config(text=str(self._po_raw_yarn_path), foreground="black")
            self._save_prefs(
                po_raw_yarn_path=str(self._po_raw_yarn_path),
                po_last_dir=str(self._po_raw_yarn_path.parent),
            )

        last_export_str = self._prefs.get("po_last_export_path")
        if last_export_str and Path(last_export_str).is_file():
            self._po_last_export_path = Path(last_export_str)

        erp_dir_str = self._prefs.get("po_erp_export_dir")
        if erp_dir_str and Path(erp_dir_str).is_dir():
            self._po_erp_export_dir = Path(erp_dir_str)
            self._po_lbl_erp_dir.config(text=erp_dir_str, foreground="black")

        # po_filato_export_dir is new (Filato used to share the ERP folder)
        # -- fall back to the old shared folder on first run after
        # upgrading, so existing users keep working without reconfiguring.
        filato_dir_str = self._prefs.get("po_filato_export_dir") or erp_dir_str
        if filato_dir_str and Path(filato_dir_str).is_dir():
            self._po_filato_export_dir = Path(filato_dir_str)
            self._po_lbl_filato_dir.config(text=filato_dir_str, foreground="black")

        self._po_update_erp_file.set(self._prefs.get("po_update_erp_file", True))
        self._po_update_filato_file.set(self._prefs.get("po_update_filato_file", True))
        self._po_bagno_enabled.set(bool(self._prefs.get("po_bagno_enabled", False)))
        self._po_bagno_start.set(str(self._prefs.get("po_bagno_start", "") or ""))

        if getattr(self, "_situazione_tab", None):
            self.after_idle(self._situazione_tab.sync_shared_async)
            if hasattr(self._situazione_tab, "sync_remaining_shared_sources"):
                self.after_idle(self._situazione_tab.sync_remaining_shared_sources)
        if getattr(self, "_settimana_tab", None):
            self.after_idle(self._settimana_tab.sync_shared_async)
































    # ------------------------------------------------------------------
    # Log window integration (shared)
    # ------------------------------------------------------------------

    def _attach_log_handler(self) -> None:
        """Route logger records to the GUI log window."""
        handler = _QueueHandler(self._log_queue)
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s  %(levelname)-8s  %(message)s",
                datefmt="%H:%M:%S",
            )
        )
        logger.addHandler(handler)

    def _poll_log_queue(self) -> None:
        """Drain the log queue and append entries to the Text widget."""
        try:
            while True:
                record = self._log_queue.get_nowait()
                self._append_log(record)
        except queue.Empty:
            pass
        finally:
            self.after(100, self._poll_log_queue)

    def _append_log(self, message: str) -> None:
        """Append *message* to the log Text widget with level-based colour."""
        self._log_text.configure(state="normal")

        tag = "INFO"
        for level in ("DEBUG", "WARNING", "ERROR"):
            if level in message:
                tag = level
                break

        self._log_text.insert("end", message + "\n", tag)
        self._log_text.see("end")
        self._log_text.configure(state="disabled")
