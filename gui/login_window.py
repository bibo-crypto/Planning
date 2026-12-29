"""The sign-in window shown while the pages are built behind it."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog

from utility import auth


class LoginWindow(tk.Toplevel):
    def __init__(self, master, session: auth.Session, on_success, on_cancel, note: str = "") -> None:
        super().__init__(master)
        self.session, self.on_success = session, on_success
        self.title("Planning - Login")
        self.resizable(False, False)
        self.configure(bg="#2f455a")
        self.protocol("WM_DELETE_WINDOW", on_cancel)

        # Keep the login window deliberately compact and centered, matching the
        # operator-facing DyeMaster Pro screen rather than the main application UI.
        self.geometry("750x625")
        self.minsize(750, 625)

        background = "#2f455a"
        light_text = "#edf2f5"
        muted_text = "#c7d0d7"
        panel = tk.Frame(self, bg=background)
        panel.pack(fill="both", expand=True)

        tk.Label(panel, text="Planning", font=("Segoe UI", 39, "bold"),
                 fg=light_text, bg=background).place(relx=0.5, y=66, anchor="n")
        tk.Label(panel, text="Planning Management System", font=("Segoe UI", 17),
                 fg=muted_text, bg=background).place(relx=0.5, y=155, anchor="n")

        card = tk.Frame(panel, bg=background, highlightbackground="#81909d",
                        highlightcolor="#81909d", highlightthickness=1,
                        width=405, height=279)
        card.place(relx=0.5, y=259, anchor="n")
        card.pack_propagate(False)

        self.username = tk.StringVar(master=self)
        self.password = tk.StringVar(master=self)
        entries = []
        for y, label, variable, show in ((43, "Username:", self.username, ""),
                                        (123, "Password:", self.password, "*")):
            tk.Label(card, text=label, fg=light_text, bg=background,
                     font=("Segoe UI", 14)).place(x=41, y=y)
            entry = tk.Entry(card, textvariable=variable, show=show, width=31,
                             font=("Segoe UI", 13), bg="#ffffff", fg="#111111",
                             relief="solid", borderwidth=1, insertbackground="#111111")
            entry.place(x=39, y=y + 30, width=329, height=27)
            entries.append(entry)
        self._username_entry = entries[0]

        self.button = tk.Button(card, text="Login", command=self.login,
                                font=("Segoe UI", 13, "bold"), fg="#ffffff",
                                bg="#3498db", activebackground="#2585c0",
                                activeforeground="#ffffff", relief="flat", bd=0,
                                cursor="hand2")
        self.button.place(x=252, y=204, width=115, height=36)
        self.reset_button = tk.Button(card, text="Reset All Passwords", command=self.reset_passwords,
                                      font=("Segoe UI", 11, "bold"), fg="#ffffff", bg="#f28c18",
                                      activebackground="#d97706", activeforeground="#ffffff",
                                      relief="flat", bd=0, cursor="hand2")
        self.reset_button.place(x=39, y=204, width=189, height=36)

        self.status = tk.StringVar(master=self, value=note)
        tk.Label(panel, textvariable=self.status, fg="#f1c40f", bg=background,
                 wraplength=650, justify="left", font=("Segoe UI", 9)).place(relx=0.5, y=552,
                                                                               anchor="n")
        self.bind("<Return>", lambda _e: self.login())
        # Escape cancels the login dialog. For the initial login this has the
        # same effect as closing the window; for a user switch it returns to
        # the already-running application without changing the current user.
        self.bind("<Escape>", self._escape_cancel, add="+")
        for entry in entries:
            entry.bind("<Escape>", self._escape_cancel, add="+")
        self.button.bind("<Escape>", self._escape_cancel, add="+")
        self.reset_button.bind("<Escape>", self._escape_cancel, add="+")

        self.update_idletasks()
        width, height = 750, 625
        self.geometry(f"+{(self.winfo_screenwidth() - width) // 2}+{(self.winfo_screenheight() - height) // 3}")
        self.lift()
        self.after(50, self.focus_username)

    def focus_username(self) -> None:
        """Put the caret in Username after Tk has mapped the dialog."""
        try:
            if self.winfo_exists():
                self.deiconify()
                self.lift()
                self._username_entry.focus_force()
                self._username_entry.icursor("end")
        except tk.TclError:
            pass

    def _escape_cancel(self, _event=None):
        """Cancel from both the dialog and whichever input currently has focus."""
        self.on_cancel()
        return "break"

    def login(self) -> None:
        username, password = self.username.get().strip(), self.password.get()
        if not username or not password:
            self.status.set("Enter the user name and the password.")
            return
        if self.session.login(username, password):
            self.on_success()
        else:
            self.password.set("")
            self.status.set("Invalid user name or password.")

    def reset_passwords(self) -> None:
        """New random passwords for admin / tech / viewer, only with this installation's recovery code."""
        store = self.session.store
        if not store.has_recovery_code():
            messagebox.showerror("Reset All Passwords", "No recovery code has been created yet.\n\nAn administrator "
                                 "can create one from Users & Permissions.", parent=self)
            return
        entered = simpledialog.askstring("Reset All Passwords", "Recovery code:", show="*", parent=self)
        if entered is None:
            return
        if not store.check_recovery_code(entered):
            messagebox.showerror("Denied", "Invalid recovery code.", parent=self)
            return
        path = auth.write_credentials_file(self.session.store.reset_default_users())
        messagebox.showinfo("Done", f"New passwords saved to:\n{path or 'could not be saved'}", parent=self)
