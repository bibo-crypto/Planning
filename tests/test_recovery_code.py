"""Reset All Passwords needs the recovery code of this installation."""
import types

import pytest

from gui import login_window
from utility import auth


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "ITERATIONS", 1000)
    return auth.UserStore(tmp_path / "users.db")


def test_the_code_is_stored_hashed_and_can_be_replaced(store):
    assert not store.has_recovery_code() and not store.check_recovery_code("")
    code = store.new_recovery_code()
    assert code.replace("-", "") not in store.path.read_bytes().decode("latin-1")
    assert store.check_recovery_code(f"  {code.lower().replace('-', ' ')} ")
    assert not store.check_recovery_code("0000-0000-0000-0000")
    newer = store.new_recovery_code()
    assert not store.check_recovery_code(code) and store.check_recovery_code(newer)


@pytest.mark.parametrize("right", [True, False])
def test_reset_button_only_works_with_the_right_code(store, monkeypatch, right):
    admin = store.create_default_users()["admin"]
    code = store.new_recovery_code()
    monkeypatch.setenv("PLANNING_RESET_CODE", "chosen-by-anybody")       # no longer accepted
    monkeypatch.setattr(login_window.simpledialog, "askstring",
                        lambda *a, **k: code if right else "chosen-by-anybody")
    for name in ("showinfo", "showerror"):
        monkeypatch.setattr(login_window.messagebox, name, lambda *a, **k: None)
    written = {}
    monkeypatch.setattr(auth, "write_credentials_file", lambda users: written.update(users))
    window = types.SimpleNamespace(session=auth.Session(store))

    login_window.LoginWindow.reset_passwords(window)

    assert bool(written) == right
    assert (store.authenticate("admin", admin) is None) == right


def test_the_first_password_file_carries_the_code(tmp_path, monkeypatch):
    monkeypatch.setenv("PLANNING_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(auth, "db_path", lambda: tmp_path / "users.db")
    path = auth.write_credentials_file({"admin": "secret"}, "AAAA-BBBB")
    assert "AAAA-BBBB" in path.read_text(encoding="utf-8")
