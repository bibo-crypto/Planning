"""Users & Permissions (administrators)."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from utility import auth


class UsersWindow(tk.Toplevel):
    def __init__(self, master, session: auth.Session) -> None:
        super().__init__(master)
        self.session, self.store = session, session.store
        self.selected: int | None = None
        self.title("Users & Permissions")
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", self._escape_close, add="+")

        columns = ("username", "role", "active", "last_login")
        self.tree = ttk.Treeview(self, columns=columns, show="headings", height=12)
        for column, title, width in zip(columns, ("User", "Role", "Active", "Last login"), (140, 80, 60, 150)):
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._selected_user())

        form = ttk.Frame(self, padding=10)
        form.grid(row=0, column=1, sticky="n")
        self.username, self.password = tk.StringVar(master=self), tk.StringVar(master=self)
        self.role = tk.StringVar(master=self, value="viewer")
        self.active = tk.BooleanVar(master=self, value=True)
        ttk.Label(form, text="User name").pack(anchor="w")
        self.username_entry = ttk.Entry(form, textvariable=self.username, width=28)
        self.username_entry.pack(anchor="w")
        self.username_entry.bind("<Escape>", self._escape_close, add="+")
        ttk.Label(form, text="New password (empty = keep)").pack(anchor="w", pady=(6, 0))
        ttk.Entry(form, textvariable=self.password, show="*", width=28).pack(anchor="w")
        ttk.Label(form, text="Role").pack(anchor="w", pady=(6, 0))
        role = ttk.Combobox(form, textvariable=self.role, values=auth.ROLES, state="readonly", width=12)
        role.pack(anchor="w")
        role.bind("<<ComboboxSelected>>", lambda _e: self._role_defaults())
        ttk.Checkbutton(form, text="Active", variable=self.active).pack(anchor="w", pady=4)
        box = ttk.LabelFrame(form, text=" Permissions ", padding=6)
        box.pack(fill="x", pady=4)
        self.permissions = {}
        for key, (title, description) in auth.PERMISSIONS.items():
            self.permissions[key] = tk.BooleanVar(master=self)
            ttk.Checkbutton(box, text=f"{title} - {description}", variable=self.permissions[key]).pack(anchor="w")
        page_box = ttk.LabelFrame(form, text=" Visible pages ", padding=6)
        page_box.pack(fill="x", pady=4)
        self.page_permissions = {}
        for index, (key, (title, _description)) in enumerate(auth.PAGE_PERMISSIONS.items()):
            self.page_permissions[key] = tk.BooleanVar(master=self)
            ttk.Checkbutton(page_box, text=title, variable=self.page_permissions[key]).grid(
                row=index // 2, column=index % 2, sticky="w", padx=(0, 12), pady=1,
            )
        buttons = ttk.Frame(form)
        buttons.pack(fill="x", pady=(8, 0))
        for text, command in (("Save", self.save), ("New user", self.new), ("Delete", self.delete)):
            ttk.Button(buttons, text=text, command=command).pack(side="left", padx=(0, 6))
        if session.user and session.user.role == "admin":
            ttk.Button(form, text="New recovery code", command=self.new_recovery_code).pack(anchor="w", pady=(8, 0))
        self._load()
        self.new()
        self.after(50, self._focus_username)

    def _focus_username(self) -> None:
        try:
            if self.winfo_exists():
                self.lift()
                self.username_entry.focus_force()
                self.username_entry.icursor("end")
        except tk.TclError:
            pass

    def _close(self) -> None:
        if self.winfo_exists():
            self.destroy()

    def _escape_close(self, _event=None):
        self._close()
        return "break"

    def _load(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for user in self.store.users():
            self.tree.insert("", "end", iid=str(user.id),
                             values=(user.username, user.role, "Yes" if user.active else "No", user.last_login or "-"))

    def _selected_user(self) -> None:
        picked = self.tree.selection()
        user = self.store.get(int(picked[0])) if picked else None
        if user is None:
            return
        self.selected = user.id
        self.username.set(user.username)
        self.password.set("")
        self.role.set(user.role)
        self.active.set(user.active)
        allowed = self.store.permissions(user)
        for key, variable in self.permissions.items():
            variable.set(key in allowed)
        visible_pages = self.store.page_permissions(user)
        for key, variable in self.page_permissions.items():
            variable.set(key in visible_pages)

    def _role_defaults(self) -> None:
        for key, variable in self.permissions.items():
            variable.set(key in auth.ROLE_PERMISSIONS[self.role.get()])
        for key, variable in self.page_permissions.items():
            variable.set(key in auth.PAGE_ROLE_PERMISSIONS[self.role.get()])

    def new(self) -> None:
        self.tree.selection_remove(*self.tree.selection())
        self.selected = None
        self.username.set("")
        self.password.set("")
        self.role.set("viewer")
        self.active.set(True)
        self._role_defaults()

    def new_recovery_code(self) -> None:
        user = self.store.get(self.session.user.id) if self.session.user else None
        if user is None or user.role != "admin" or not user.active:
            messagebox.showwarning("Not allowed", "Only an administrator can create a recovery code.", parent=self)
            return
        if self.store.has_recovery_code() and not messagebox.askyesno(
                "New recovery code", "The current recovery code will stop working. Continue?", parent=self):
            return
        self._show_recovery_code(self.store.new_recovery_code())

    def _show_recovery_code(self, code: str) -> None:
        """Shown once, in a box it can be copied from; only its hash is kept."""
        simpledialog.askstring("Recovery code", "Copy this code and keep it safe. It will not be shown again.",
                               initialvalue=code, parent=self)

    def _refused(self) -> bool:
        if self.session.has("can_manage_users"):
            return False
        messagebox.showwarning("Not allowed", "Only an administrator can change users.", parent=self)
        return True

    def save(self) -> None:
        if self._refused():
            return
        try:
            if self.selected is None:
                self.selected = self.store.add(self.username.get(), self.password.get(), self.role.get())
            self.store.update(self.selected, self.username.get(), self.role.get(), self.active.get(),
                              self.password.get())
            self.store.set_permissions(self.selected, {k for k, v in self.permissions.items() if v.get()})
            self.store.set_page_permissions(self.selected, {k for k, v in self.page_permissions.items() if v.get()})
            if self.session.user and self.session.user.id == self.selected:
                refresh = getattr(self.master, "_apply_page_visibility", None)
                if refresh:
                    refresh()
        except auth.AuthError as exc:
            messagebox.showerror("Users", str(exc), parent=self)
            return
        self.password.set("")
        self._load()
        self.tree.selection_set(str(self.selected))

    def delete(self) -> None:
        if self.selected is None or self._refused():
            return
        if self.session.user and self.session.user.id == self.selected:
            messagebox.showerror("Users", "You cannot delete the account you are signed in with.", parent=self)
            return
        if not messagebox.askyesno("Delete user", f"Delete {self.username.get()}?", parent=self):
            return
        try:
            self.store.delete(self.selected)
        except auth.AuthError as exc:
            messagebox.showerror("Users", str(exc), parent=self)
            return
        self._load()
        self.new()
