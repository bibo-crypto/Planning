"""Start-up with the login: pages are built without a sign-in, on a new profile and on a saved one."""
import importlib.util
import time
from pathlib import Path

import pytest

from utility import auth

ROOT = Path(__file__).resolve().parents[1]


def _smoke():
    spec = importlib.util.spec_from_file_location("smoke_exe", ROOT / "ci" / "smoke_exe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_main_py_finishes_starting_on_an_empty_then_a_saved_profile(tmp_path):
    """What the EXE smoke test does, from source: nobody types a password."""
    tk = pytest.importorskip("tkinter")
    try:
        tk.Tk().destroy()
    except tk.TclError:
        pytest.skip("no display")
    import sys
    smoke = _smoke()
    command = [sys.executable, str(ROOT / "main.py")]

    assert smoke.run_once(command, tmp_path, "empty profile", 90) == []
    assert smoke.run_once(command, tmp_path, "saved profile", 90) == []
    log = smoke._read_logs(tmp_path)
    assert log.count("Startup: login window shown") == 2


def _pump(app, until, seconds=60):
    deadline = time.time() + seconds
    while not until() and time.time() < deadline:
        app.update()
        time.sleep(0.01)
    assert until()


@pytest.mark.parametrize("role", ["viewer", "admin"])
def test_saved_profile_shows_each_role_its_pages_and_the_loop_keeps_running(tmp_path, monkeypatch, role):
    tk = pytest.importorskip("tkinter")
    from gui import ConverterApp

    monkeypatch.setattr(auth, "ITERATIONS", 1000)
    monkeypatch.setattr(auth, "db_path", lambda: tmp_path / "users.db")
    monkeypatch.setattr(auth, "write_credentials_file", lambda _users: pytest.fail("a saved profile has its users"))
    auth.UserStore().add("someone", "secret1", role)
    try:
        app = ConverterApp(require_login=True)
    except tk.TclError:
        pytest.skip("no display")
    try:
        app._check_for_updates = lambda: None
        app.report_callback_exception = lambda *error: pytest.fail(str(error[1]))
        beats = []

        def beat():
            beats.append(app._pages_built)
            app.after(20, beat)

        app.after(1, beat)
        _pump(app, lambda: app._pages_built)
        _pump(app, lambda: beats.count(True) >= 3)          # timers still run after the build
        assert app._login_window is not None and app._login_window.winfo_exists()

        app._login_window.username.set("someone")
        app._login_window.password.set("secret1")
        app._login_window.login()
        app.update()

        notebook = app._page_notebook
        visible = {key for key, tab in app._page_tab_ids.items() if notebook.tab(tab, "state") != "hidden"}
        assert visible == auth.PAGE_ROLE_PERMISSIONS[role]
        assert str(notebook.select()) == app._page_tab_ids["page_overview"]
    finally:
        app.destroy()
        auth.disable()
