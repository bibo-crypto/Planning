"""Users, passwords and permissions (the scheme of DyeMaster Pro).

Passwords are stored as salted PBKDF2-SHA256.  Until :func:`enable` is called (tests, scripts) there is no
login and every action is allowed; once enabled, nothing is allowed before somebody signs in.
"""
from __future__ import annotations

import functools
import hashlib
import hmac
import os
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from utility.utils import APP_DATA_DIR, logger

ITERATIONS = 200_000
MIN_PASSWORD_LENGTH = 6
ROLES = ("admin", "tech", "viewer")

PERMISSIONS = {
    "can_import_data": ("Upload data", "Upload or replace the source files and folders."),
    "can_edit": ("Add / Edit", "Change master data, categories and order details."),
    "can_delete": ("Delete", "Delete master data, categories, orders and shipped colours."),
    "can_backup": ("Backup / Restore", "Create and restore backups."),
    "can_check_updates": ("Updates", "Be offered new versions of the program."),
    "can_manage_users": ("Manage users", "Open the Users page."),
}
ROLE_PERMISSIONS = {
    "admin": set(PERMISSIONS),
    "tech": {"can_import_data", "can_edit", "can_check_updates"},
    "viewer": set(),
}

# Page visibility is separate from action permissions. A user may be allowed to
# see a dashboard while still being unable to edit or import anything on it.
PAGE_PERMISSIONS = {
    "page_overview": ("Overview", "Main dashboard and summary."),
    "page_machine_timeline": ("Machine Timeline", "Machine schedule and timeline."),
    "page_shared_orders": ("Shared Orders", "Shared customer orders."),
    "page_biglietti": ("Biglietti", "Tickets and customer documents."),
    "page_ordine": ("Ordine", "Purchase and production orders."),
    "page_invoice": ("Invoice", "Bolla and invoice workflows."),
    "page_situazione": ("Situazione", "Situation and stock pages."),
    "page_magazino": ("Magazino Filato", "Yarn warehouse."),
    "page_prezzi": ("Prezzi", "Prices and price lists."),
    "page_master_data": ("Master Data", "Master data and Data Elvy."),
    "page_data_analysis": ("Data Analysis", "Data checks and analysis."),
    "page_log": ("Log", "Application log."),
}
PAGE_ROLE_PERMISSIONS = {
    "admin": set(PAGE_PERMISSIONS),
    "tech": set(PAGE_PERMISSIONS),
    "viewer": {"page_overview", "page_machine_timeline", "page_situazione"},
}


def db_path() -> Path:
    return Path(APP_DATA_DIR) / "auth" / "users.db"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt, expected = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iterations))
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, AttributeError):
        return False


@dataclass(frozen=True)
class User:
    id: int
    username: str
    role: str
    active: bool
    last_login: str | None


class AuthError(ValueError):
    """A request the user store refuses; the message is shown to the person."""


class UserStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                       "username TEXT UNIQUE NOT NULL COLLATE NOCASE, password_hash TEXT NOT NULL, "
                       "role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, last_login TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS user_permissions (user_id INTEGER NOT NULL, "
                       "permission TEXT NOT NULL, allowed INTEGER NOT NULL, PRIMARY KEY (user_id, permission))")
            db.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def users(self) -> list[User]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT id, username, role, active, last_login FROM users ORDER BY id").fetchall()
        return [User(i, name, role, bool(active), last) for i, name, role, active, last in rows]

    def get(self, user_id: int) -> User | None:
        return next((u for u in self.users() if u.id == user_id), None)

    def create_default_users(self) -> dict[str, str]:
        """On a fresh store only: admin / tech / viewer with random passwords, returned once."""
        if self.users():
            return {}
        created = {role: secrets.token_urlsafe(9) for role in ROLES}
        for role, password in created.items():
            self.add(role, password, role)
        return created

    def _recovery_hash(self) -> str:
        with closing(self._connect()) as db:
            row = db.execute("SELECT value FROM app_settings WHERE key='recovery_code'").fetchone()
        return row[0] if row else ""

    def has_recovery_code(self) -> bool:
        return bool(self._recovery_hash())

    def new_recovery_code(self) -> str:
        """Make this installation's recovery code.  Only its hash is stored; the old code stops working."""
        raw = secrets.token_hex(8).upper()
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO app_settings VALUES ('recovery_code', ?)", (hash_password(raw),))
        return "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))

    def check_recovery_code(self, entered: str) -> bool:
        stored = self._recovery_hash()
        raw = "".join(entered.split()).replace("-", "").upper()      # dashes, spaces and case do not matter
        return bool(stored and raw) and verify_password(raw, stored)

    def reset_default_users(self) -> dict[str, str]:
        """Emergency: give admin / tech / viewer new passwords. Other accounts are not touched."""
        created = {role: secrets.token_urlsafe(9) for role in ROLES}
        with closing(self._connect()) as db, db:
            for role, password in created.items():
                db.execute("INSERT INTO users (username, password_hash, role, active) VALUES (?, ?, ?, 1) "
                           "ON CONFLICT(username) DO UPDATE SET password_hash=excluded.password_hash, "
                           "role=excluded.role, active=1", (role, hash_password(password), role))
        return created

    def authenticate(self, username: str, password: str) -> User | None:
        with closing(self._connect()) as db, db:
            row = db.execute("SELECT id, password_hash, active FROM users WHERE username = ?",
                             (username.strip(),)).fetchone()
            if not row or not row[2] or not verify_password(password, row[1]):
                return None
            db.execute("UPDATE users SET last_login = datetime('now', 'localtime') WHERE id = ?", (row[0],))
        return self.get(row[0])

    @staticmethod
    def _check(username: str, role: str, password: str | None) -> None:
        if not username.strip():
            raise AuthError("Enter a user name.")
        if role not in ROLES:
            raise AuthError("Choose a role.")
        if password is not None and len(password) < MIN_PASSWORD_LENGTH:
            raise AuthError(f"The password needs at least {MIN_PASSWORD_LENGTH} characters.")

    def add(self, username: str, password: str, role: str) -> int:
        self._check(username, role, password)
        try:
            with closing(self._connect()) as db, db:
                return db.execute("INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                                  (username.strip(), hash_password(password), role)).lastrowid
        except sqlite3.IntegrityError as exc:
            raise AuthError("That user name already exists.") from exc

    def _keep_an_admin(self, user_id: int, role: str, active: bool) -> None:
        admins = [u.id for u in self.users() if u.role == "admin" and u.active]
        if admins == [user_id] and (role != "admin" or not active):
            raise AuthError("This is the only active administrator. Make another one first.")

    def update(self, user_id: int, username: str, role: str, active: bool, password: str = "") -> None:
        """Save one account; an empty password keeps the current one."""
        self._check(username, role, password or None)
        self._keep_an_admin(user_id, role, active)
        try:
            with closing(self._connect()) as db, db:
                db.execute("UPDATE users SET username=?, role=?, active=? WHERE id=?",
                           (username.strip(), role, int(active), user_id))
                if password:
                    db.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(password), user_id))
        except sqlite3.IntegrityError as exc:
            raise AuthError("That user name already exists.") from exc

    def delete(self, user_id: int) -> None:
        self._keep_an_admin(user_id, "viewer", False)
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM user_permissions WHERE user_id=?", (user_id,))
            db.execute("DELETE FROM users WHERE id=?", (user_id,))

    def overrides(self, user_id: int) -> dict[str, bool]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT permission, allowed FROM user_permissions WHERE user_id=?", (user_id,))
            return {name: bool(allowed) for name, allowed in rows.fetchall()}

    def set_permissions(self, user_id: int, allowed: set[str]) -> None:
        """Store only what differs from the role, so a later role change still applies."""
        user = self.get(user_id)
        if user is None:
            raise AuthError("That user no longer exists.")
        base = ROLE_PERMISSIONS[user.role]
        with closing(self._connect()) as db, db:
            placeholders = ",".join("?" for _ in PERMISSIONS)
            db.execute(f"DELETE FROM user_permissions WHERE user_id=? AND permission IN ({placeholders})",
                       (user_id, *PERMISSIONS))
            db.executemany("INSERT INTO user_permissions VALUES (?, ?, ?)",
                           [(user_id, p, int(p in allowed)) for p in PERMISSIONS if (p in allowed) != (p in base)])

    def set_page_permissions(self, user_id: int, allowed: set[str]) -> None:
        """Save page visibility overrides without changing action permissions."""
        user = self.get(user_id)
        if user is None:
            raise AuthError("That user no longer exists.")
        base = PAGE_ROLE_PERMISSIONS.get(user.role, set())
        with closing(self._connect()) as db, db:
            placeholders = ",".join("?" for _ in PAGE_PERMISSIONS)
            db.execute(f"DELETE FROM user_permissions WHERE user_id=? AND permission IN ({placeholders})",
                       (user_id, *PAGE_PERMISSIONS))
            db.executemany("INSERT INTO user_permissions VALUES (?, ?, ?)",
                           [(user_id, p, int(p in allowed)) for p in PAGE_PERMISSIONS
                            if (p in allowed) != (p in base)])

    def permissions(self, user: User) -> set[str]:
        allowed = set(ROLE_PERMISSIONS.get(user.role, set()))
        for name, value in self.overrides(user.id).items():
            if name in PERMISSIONS:
                allowed.add(name) if value else allowed.discard(name)
        if user.role == "admin":
            allowed.add("can_manage_users")     # an administrator can never be locked out of the Users page
        return allowed

    def page_permissions(self, user: User) -> set[str]:
        allowed = set(PAGE_ROLE_PERMISSIONS.get(user.role, set()))
        for name, value in self.overrides(user.id).items():
            if name in PAGE_PERMISSIONS:
                allowed.add(name) if value else allowed.discard(name)
        return allowed


class Session:
    def __init__(self, store: UserStore) -> None:
        self.store = store
        self.user: User | None = None

    def login(self, username: str, password: str) -> bool:
        self.user = self.store.authenticate(username, password)
        return self.user is not None

    def logout(self) -> None:
        self.user = None

    def has(self, permission: str) -> bool:
        if self.user is None:
            return False
        fresh = self.store.get(self.user.id)          # a change on the Users page applies at once
        return bool(fresh and fresh.active and permission in self.store.permissions(fresh))


_session: Session | None = None


def enable(store: UserStore | None = None) -> Session:
    global _session
    _session = Session(store or UserStore())
    return _session


def disable() -> None:
    global _session
    _session = None


def session() -> Session | None:
    return _session


def allowed(permission: str) -> bool:
    return _session is None or _session.has(permission)


def page_allowed(permission: str) -> bool:
    if _session is None or _session.user is None:
        return _session is None
    return permission in _session.store.page_permissions(_session.user)


def deny(permission: str) -> None:
    from tkinter import messagebox
    logger.info("Refused: %s needs %s", _session.user.username if _session and _session.user else "-", permission)
    messagebox.showwarning("Not allowed", f"Your account does not have the permission "
                                          f"“{PERMISSIONS[permission][0]}”.")


def requires(*permissions: str):
    """Guard a button handler. The message is shown and the handler is not run when not allowed."""
    def decorate(func):
        @functools.wraps(func)
        def guarded(*args, **kwargs):
            for permission in permissions:
                if not allowed(permission):
                    deny(permission)
                    return None
            return func(*args, **kwargs)
        return guarded
    return decorate


def write_credentials_file(created: dict[str, str], recovery_code: str = "") -> Path | None:
    """Hand the generated passwords over on the Desktop (else in the data folder)."""
    home = Path.home()
    text = "\n".join(["Planning - login passwords", "=" * 40,
                      *(f"{name:<8}/ {password}" for name, password in created.items()), "=" * 40,
                      *(["", f"Recovery code (for Reset All Passwords): {recovery_code}",
                         "Keep it somewhere safe. Give it to the responsible manager only.", ""]
                        if recovery_code else []),
                      "Delete this file after changing the passwords inside the program.", ""])
    folders = [home / "Desktop", home / "OneDrive" / "Desktop", db_path().parent]
    if os.environ.get("PLANNING_DATA_DIR"):
        folders = [db_path().parent]
    for folder in folders:
        try:
            if folder.is_dir():
                path = folder / "Planning_LOGIN.txt"
                path.write_text(text, encoding="utf-8")
                return path
        except OSError:
            logger.warning("Could not write the login file to %s", folder, exc_info=True)
    return None
