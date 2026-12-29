"""Login, passwords, permissions, and the pages being built behind the login window."""
import time

import pytest

from utility import auth


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "ITERATIONS", 1000)
    yield auth.UserStore(tmp_path / "users.db")
    auth.disable()


def test_passwords_are_salted_pbkdf2(store):
    first, second = auth.hash_password("secret1"), auth.hash_password("secret1")
    assert first.startswith("pbkdf2_sha256$") and first != second and "secret1" not in first
    assert auth.verify_password("secret1", first) and not auth.verify_password("secret2", first)


def test_default_users_are_created_once(store):
    created = store.create_default_users()
    assert set(created) == {"admin", "tech", "viewer"}
    assert store.create_default_users() == {}
    assert store.authenticate("ADMIN", created["admin"]).role == "admin"
    assert store.authenticate("admin", "wrong") is None


def test_role_permissions_overrides_and_live_changes(store):
    user_id = store.add("sara", "secret1", "viewer")
    session = auth.enable(store)
    assert not auth.allowed("can_import_data")          # nobody signed in yet
    assert session.login("sara", "secret1") and not auth.allowed("can_import_data")
    store.set_permissions(user_id, {"can_import_data"})
    assert auth.allowed("can_import_data") and not auth.allowed("can_delete")
    store.update(user_id, "sara", "viewer", False)
    assert not auth.allowed("can_import_data")
    assert store.authenticate("sara", "secret1") is None


def test_the_last_administrator_cannot_be_removed(store):
    admin = store.add("boss", "secret1", "admin")
    with pytest.raises(auth.AuthError):
        store.delete(admin)
    with pytest.raises(auth.AuthError):
        store.update(admin, "boss", "viewer", True)
    with pytest.raises(auth.AuthError):
        store.add("x", "123", "admin")


def test_a_guarded_button_does_nothing_without_permission(store, monkeypatch):
    refused = []
    monkeypatch.setattr(auth, "deny", refused.append)
    action = auth.requires("can_delete")(lambda: "deleted")
    assert action() == "deleted"                         # no login enabled: unchanged behaviour
    store.add("v", "secret1", "viewer")
    auth.enable(store).login("v", "secret1")
    assert action() is None and refused == ["can_delete"]


def test_pages_are_built_behind_the_login_window(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    from gui import ConverterApp

    monkeypatch.setattr(auth, "ITERATIONS", 1000)
    monkeypatch.setattr(auth, "db_path", lambda: tmp_path / "auth" / "users.db")
    created = {}
    monkeypatch.setattr(auth, "write_credentials_file", lambda users, code="": created.update(users) or tmp_path / "x.txt")
    try:
        app = ConverterApp(require_login=True)
    except tk.TclError:
        pytest.skip("no display")
    try:
        app._check_for_updates = lambda: None
        app.report_callback_exception = lambda *error: pytest.fail(str(error[1]))
        deadline = time.time() + 60
        while not app._pages_built and time.time() < deadline:
            app.update()
        assert app._pages_built and app.state() == "withdrawn" and app._login_window is not None

        window = app._login_window
        window.username.set("viewer")
        window.password.set("wrong")
        window.login()
        assert app.state() == "withdrawn"
        window.username.set("viewer")
        window.password.set(created["viewer"])
        window.login()
        app.update()

        assert app.state() != "withdrawn" and app._login_window is None
        assert not app._users_button.winfo_ismapped()
    finally:
        app.destroy()
        auth.disable()
