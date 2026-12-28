from __future__ import annotations

from utility import auth
import tkinter as tk
from tkinter import messagebox, ttk

from calculate import prezzi as prezzi_logic
from utility import master_data
from utility.utils import bind_escape_to_close, keep_window_on_top, logger


class MasterDataTab(ttk.Frame):
    """Small local CRUD screen for controlled reference data."""

    SCHEMAS = {
        "Customers": ("customers", ("code", "name")),
        "Machines": ("machines", ("code", "number", "rocche")),
        "Delave -> Lino": ("delave_map", ("delave_articolo", "raw_articolo", "titolo")),
        # Biglietti finds the customer of every Data Biglietti row from the start of its Articolo.
        "Articolo -> Cliente": ("articolo_clients", ("articolo", "cliente", "codice_cliente")),
    }

    REVIEW_COLUMNS = (
        ("articolo", "Articolo", 110), ("descrizione", "Descrizione", 220),
        ("customer", "Client", 80), ("colori", "Colori", 60),
        ("suggestion", "Suggested category", 200), ("evidence", "Matches", 70),
    )

    def __init__(self, parent, on_data_changed=None, prezzi_tab=None, extra_pages=None):
        """*extra_pages*: [(tab label, builder(page_frame))] -- pages that other parts of the
        application keep under Master Data (for example "Data Elvy", the Elvy->Delta article
        mapping). Each builder fills the empty page frame it is given."""
        super().__init__(parent)
        self._data = master_data.load()
        self._on_data_changed = on_data_changed or (lambda: None)
        self._prezzi_tab = prezzi_tab
        self._extra_pages = list(extra_pages or [])
        self._trees = {}
        self.book = None
        self.extra_page_frames = {}
        self._build()

    def _build(self):
        """Build the Master Data page: a notebook with one editable table per master schema, plus the category review."""
        self.columnconfigure(0, weight=1); self.rowconfigure(0, weight=1)
        book = ttk.Notebook(self); book.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        self.book = book
        for label, (key, columns) in self.SCHEMAS.items():
            frame = ttk.Frame(book, padding=8); frame.columnconfigure(0, weight=1); frame.rowconfigure(0, weight=1)
            tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
            for col in columns:
                tree.heading(col, text=col.replace("_", " ").title())
                tree.column(col, width=180, anchor="w")
            scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
            scroll.grid(row=0, column=3, sticky="ns")
            tree.configure(yscrollcommand=scroll.set)
            tree.grid(row=0, column=0, columnspan=3, sticky="nsew")
            ttk.Button(frame, text="Add", command=lambda k=key: self._edit(k)).grid(row=1, column=0, sticky="w", pady=(8, 0))
            ttk.Button(frame, text="Edit", command=lambda k=key: self._edit(k)).grid(row=1, column=1, padx=5, pady=(8, 0))
            ttk.Button(frame, text="Delete", command=lambda k=key: self._delete(k)).grid(row=1, column=2, sticky="e", pady=(8, 0))
            book.add(frame, text=label); self._trees[key] = tree
            self._refresh(key)
        for label, builder in self._extra_pages:
            page = ttk.Frame(book)
            book.add(page, text=label)
            self.extra_page_frames[label] = page
            try:
                builder(page)
            except Exception:  # noqa: BLE001 -- one broken page must not take the rest of Master Data with it
                logger.exception("Master Data: couldn't build the %r page", label)
                ttk.Label(page, text=f"The {label} page could not be loaded. See the log for details.",
                          foreground="#b91c1c").pack(padx=16, pady=16, anchor="w")
        self._build_category_review(book)
        self._build_category_management(book)
        self.bind("<Map>", lambda _event: self._refresh_category_review())

    def _refresh(self, key):
        tree = self._trees[key]; tree.delete(*tree.get_children())
        columns = self.SCHEMAS[next(label for label, (k, _) in self.SCHEMAS.items() if k == key)][1]
        for item in self._data[key]: tree.insert("", "end", values=[item.get(c, "") for c in columns])

    @auth.requires("can_edit")
    def _edit(self, key):
        """Open a dialog to add or edit the selected row of a master table (one entry per column) and save it."""
        label, columns = next((label, schema[1]) for label, schema in self.SCHEMAS.items() if schema[0] == key)
        tree = self._trees[key]; selected = tree.selection()
        old = self._data[key][tree.index(selected[0])] if selected else {}
        win = tk.Toplevel(self); keep_window_on_top(win); win.title(f"{label} - Edit"); win.transient(self); win.grab_set()
        bind_escape_to_close(win)
        entries = {}
        for row, col in enumerate(columns):
            ttk.Label(win, text=col.replace("_", " ").title()).grid(row=row, column=0, padx=8, pady=5, sticky="w")
            entry = ttk.Entry(win, width=36); entry.insert(0, str(old.get(col, ""))); entry.grid(row=row, column=1, padx=8, pady=5); entries[col] = entry
        def save_item():
            item = {col: entries[col].get().strip() for col in columns}
            if not item[columns[0]]:
                messagebox.showwarning("Missing value", f"{columns[0]} is required.", parent=win); return
            if key == "machines":
                problem = master_data.validate_machine(item, self._data[key], tree.index(selected[0]) if selected else None)
                if problem:
                    messagebox.showwarning("Invalid machine", problem, parent=win); return
            if key == "articolo_clients":
                problem = master_data.validate_articolo_client(item, self._data[key], tree.index(selected[0]) if selected else None)
                if problem:
                    messagebox.showwarning("Invalid Articolo -> Cliente", problem, parent=win); return
            if selected: self._data[key][tree.index(selected[0])] = item
            else: self._data[key].append(item)
            master_data.save(self._data); self._refresh(key); self._on_data_changed(); win.destroy()
        ttk.Button(win, text="Save", command=save_item).grid(row=len(columns), column=0, columnspan=2, pady=10)

    @auth.requires("can_delete")
    def _delete(self, key):
        tree = self._trees[key]; selected = tree.selection()
        if not selected: return
        if not messagebox.askyesno("Confirm delete", "Delete selected item?", parent=self): return
        del self._data[key][tree.index(selected[0])]; master_data.save(self._data); self._refresh(key); self._on_data_changed()

    def _build_category_review(self, book):
        """Build the "category review" section: the table of articles whose price
        category could not be decided automatically, the controls to assign one
        (Assign category / Refresh) and the table of the manual overrides.
        """
        frame = ttk.Frame(book, padding=8)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=3)
        frame.rowconfigure(5, weight=1)
        self._review_status = tk.StringVar()
        ttk.Label(
            frame, textvariable=self._review_status, wraplength=760, justify="left",
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))

        columns = [name for name, _label, _width in self.REVIEW_COLUMNS]
        self._review_tree = ttk.Treeview(
            frame, columns=columns, show="headings", selectmode="browse", height=6,
        )
        for name, label, width in self.REVIEW_COLUMNS:
            self._review_tree.heading(name, text=label)
            self._review_tree.column(name, width=width, anchor="w")
        self._review_tree.grid(row=1, column=0, columnspan=3, sticky="nsew")
        review_scroll = ttk.Scrollbar(frame, orient="vertical", command=self._review_tree.yview)
        review_scroll.grid(row=1, column=3, sticky="ns")
        self._review_tree.configure(yscrollcommand=review_scroll.set)
        self._review_tree.bind("<<TreeviewSelect>>", self._on_review_select)

        controls = ttk.Frame(frame)
        controls.grid(row=2, column=0, columnspan=3, sticky="ew", pady=8)
        ttk.Label(controls, text="Category:").pack(side="left")
        self._review_category = ttk.Combobox(controls, width=40)
        self._review_category.pack(side="left", padx=6)
        ttk.Button(
            controls, text="Assign category", command=self._assign_category,
        ).pack(side="left", padx=(0, 5))
        ttk.Button(
            controls, text="Refresh", command=self._refresh_category_review,
        ).pack(side="left")

        ttk.Label(frame, text="Assigned manually", font=("Segoe UI", 9, "bold")).grid(
            row=4, column=0, sticky="w",
        )
        self._override_tree = ttk.Treeview(
            frame, columns=("articolo", "category"), show="headings",
            selectmode="browse", height=3,
        )
        self._override_tree.heading("articolo", text="Articolo")
        self._override_tree.column("articolo", width=140, anchor="w")
        self._override_tree.heading("category", text="Category")
        self._override_tree.column("category", width=260, anchor="w")
        self._override_tree.grid(row=5, column=0, columnspan=3, sticky="nsew", pady=(4, 0))
        override_scroll = ttk.Scrollbar(frame, orient="vertical", command=self._override_tree.yview)
        override_scroll.grid(row=5, column=3, sticky="ns", pady=(4, 0))
        self._override_tree.configure(yscrollcommand=override_scroll.set)
        ttk.Button(
            frame, text="Remove assignment", command=self._remove_override,
        ).grid(row=6, column=0, sticky="w", pady=(8, 0))
        book.add(frame, text="Category Review")

    def _build_category_management(self, book):
        frame = ttk.Frame(book, padding=8)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        ttk.Label(
            frame,
            text=(
                "Rename a category or merge it into another one. Removing a category leaves its "
                "articles unassigned; they will not inherit prices from that category."
            ),
            wraplength=760,
            justify="left",
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

        self._category_tree = ttk.Treeview(
            frame, columns=("category", "articles"), show="headings", selectmode="browse", height=12,
        )
        self._category_tree.heading("category", text="Category")
        self._category_tree.column("category", width=360, anchor="w")
        self._category_tree.heading("articles", text="Articles")
        self._category_tree.column("articles", width=90, anchor="center")
        self._category_tree.grid(row=1, column=0, columnspan=3, sticky="nsew")
        self._category_tree.bind("<Double-1>", self._open_category_articles)
        category_scroll = ttk.Scrollbar(frame, orient="vertical", command=self._category_tree.yview)
        category_scroll.grid(row=1, column=3, sticky="ns")
        self._category_tree.configure(yscrollcommand=category_scroll.set)

        controls = ttk.Frame(frame)
        controls.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        ttk.Label(controls, text="Rename / merge selected category into:").pack(side="left")
        self._category_target = ttk.Combobox(controls, width=38)
        self._category_target.pack(side="left", padx=6)
        ttk.Button(
            controls, text="Apply", command=self._rename_or_merge_category,
        ).pack(side="left", padx=(0, 5))
        ttk.Button(
            controls, text="Delete category", command=self._delete_category,
        ).pack(side="left")
        ttk.Button(
            controls, text="Refresh", command=self._refresh_category_management,
        ).pack(side="right")
        # What was renamed / merged / removed, with an undo.
        ttk.Label(frame, text="Changes made (select one to undo it)", font=("Segoe UI", 9, "bold")).grid(
            row=3, column=0, sticky="w", pady=(10, 0))
        self._category_changes = ttk.Treeview(
            frame, columns=("category", "becomes"), show="headings", selectmode="browse", height=4)
        self._category_changes.heading("category", text="Category")
        self._category_changes.column("category", width=300, anchor="w")
        self._category_changes.heading("becomes", text="Became")
        self._category_changes.column("becomes", width=300, anchor="w")
        self._category_changes.grid(row=4, column=0, columnspan=3, sticky="ew")
        ttk.Button(frame, text="Undo selected change", command=self._undo_category_change).grid(
            row=5, column=0, sticky="w", pady=(6, 0))
        book.add(frame, text="Categories")
        self._refresh_category_management()

    def _category_rows(self, category):
        df = getattr(self._prezzi_tab, "prezzi_df", None)
        if df is None or getattr(df, "empty", True) or not {"CLARTICOLO", "CATEGORY"}.issubset(df.columns):
            return []
        wanted = str(category).strip().casefold()
        rows = []
        seen = set()
        for row in df.itertuples(index=False):
            article = str(getattr(row, "CLARTICOLO", "") or "").strip().upper()
            current = str(getattr(row, "CATEGORY", "") or "").strip()
            if not article or article in seen or current.casefold() != wanted:
                continue
            seen.add(article)
            rows.append((article, str(getattr(row, "DESCRIZARTICOLOLI", "") or "").strip(), current))
        return rows

    def _open_category_articles(self, _event=None):
        selected = self._category_tree.selection()
        if not selected:
            return
        category = selected[0]
        win = tk.Toplevel(self)
        keep_window_on_top(win)
        win.title(f"Category articles - {category}")
        win.transient(self)
        bind_escape_to_close(win)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(1, weight=1)
        ttk.Label(win, text=f"Articles assigned to: {category}").grid(
            row=0, column=0, columnspan=3, sticky="w", padx=10, pady=(10, 6)
        )
        tree = ttk.Treeview(win, columns=("articolo", "descrizione", "category"), show="headings", selectmode="browse")
        for name, label, width in (("articolo", "Articolo", 150), ("descrizione", "Descrizione", 360), ("category", "Category", 220)):
            tree.heading(name, text=label)
            tree.column(name, width=width, anchor="w")
        tree.grid(row=1, column=0, columnspan=3, sticky="nsew", padx=(10, 0))
        scroll = ttk.Scrollbar(win, orient="vertical", command=tree.yview)
        scroll.grid(row=1, column=3, sticky="ns", padx=(0, 10))
        tree.configure(yscrollcommand=scroll.set)
        article_var = tk.StringVar()
        ttk.Label(win, text="Add an unassigned article:").grid(row=2, column=0, sticky="w", padx=10, pady=(8, 4))
        article_entry = ttk.Entry(win, textvariable=article_var, width=30)
        article_entry.grid(row=2, column=1, sticky="w", pady=(8, 4))
        status = tk.StringVar()
        ttk.Label(win, textvariable=status, foreground="#555").grid(row=3, column=0, columnspan=3, sticky="w", padx=10)

        def refresh():
            tree.delete(*tree.get_children())
            for article, description, current in self._category_rows(category):
                tree.insert("", "end", iid=article, values=(article, description, current))
            status.set(f"{len(tree.get_children())} article(s) in this category.")

        @auth.requires("can_edit")
        def add_article():
            article = article_var.get().strip().upper()
            if not article:
                messagebox.showwarning("Article", "Enter an article code first.", parent=win)
                return
            df = getattr(self._prezzi_tab, "prezzi_df", None)
            known = set()
            if df is not None and "CLARTICOLO" in df.columns:
                known = {str(value).strip().upper() for value in df["CLARTICOLO"].dropna() if str(value).strip()}
            if article not in known:
                messagebox.showwarning("Article", "This article was not found in the loaded Listini data.", parent=win)
                return
            current = prezzi_logic.category_for_article(article)
            if current and current.casefold() != category.casefold():
                messagebox.showwarning(
                    "Category mismatch",
                    f"Article {article} already belongs to '{current}'. It cannot be added to '{category}'.",
                    parent=win,
                )
                return
            if (current or "").casefold() == category.casefold():
                messagebox.showinfo("Category", "This article is already in this category.", parent=win)
                return
            try:
                prezzi_logic.save_category_override(article, category)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Category", f"Couldn't add the article:\n{exc}", parent=win)
                return
            self._apply_category_change()
            refresh()
            article_var.set("")

        @auth.requires("can_edit")
        def remove_article():
            selected_article = tree.selection()
            if not selected_article:
                messagebox.showinfo("Article", "Select an article first.", parent=win)
                return
            article = selected_article[0]
            if not messagebox.askyesno("Remove article", f"Remove {article} from '{category}' and send it to Category Review?", parent=win):
                return
            try:
                prezzi_logic.unassign_article(article)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Category", f"Couldn't remove the article:\n{exc}", parent=win)
                return
            self._apply_category_change()
            refresh()

        @auth.requires("can_delete")
        def delete_category_from_window():
            self._category_tree.selection_set(category)
            self._delete_category()
            if category not in self._category_tree.get_children():
                win.destroy()

        buttons = ttk.Frame(win)
        buttons.grid(row=4, column=0, columnspan=3, sticky="w", padx=10, pady=10)
        ttk.Button(buttons, text="Add article", command=add_article).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Remove selected article", command=remove_article).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Delete this category", command=delete_category_from_window).pack(side="left")
        refresh()
        article_entry.focus_set()

    def _refresh_category_management(self):
        if not hasattr(self, "_category_tree"):
            return
        self._category_tree.delete(*self._category_tree.get_children())
        df = getattr(self._prezzi_tab, "prezzi_df", None)
        counts = prezzi_logic.category_article_counts(df)
        names = prezzi_logic.known_categories(df)
        for name in names:
            self._category_tree.insert(
                "", "end", iid=name, values=(name, counts.get(name, 0)),
            )
        self._category_target.configure(values=names)
        self._category_changes.delete(*self._category_changes.get_children())
        for source, target in prezzi_logic.list_category_changes(df):
            self._category_changes.insert("", "end", iid=source, values=(source, target or "(removed)"))

    @auth.requires("can_edit")
    def _rename_or_merge_category(self):
        selected = self._category_tree.selection()
        if not selected:
            messagebox.showinfo("Categories", "Select a category first.", parent=self)
            return
        source = selected[0]
        target = self._category_target.get().strip()
        if not target:
            messagebox.showwarning("Categories", "Enter or choose a destination category.", parent=self)
            return
        df = getattr(self._prezzi_tab, "prezzi_df", None)
        count = prezzi_logic.category_article_counts(df).get(source, 0)
        action = "merge" if target.casefold() in {
            name.casefold() for name in prezzi_logic.known_categories(df)
        } else "rename"
        conflicts = prezzi_logic.category_merge_conflicts(source, target, df) if action == "merge" else []
        warning = ""
        if conflicts:
            warning = ("\n\nWARNING: these colours are priced differently by the two categories, so the merged category "
                       "may offer no price for them:\n  " + "\n  ".join(conflicts))
        if not messagebox.askyesno(
            "Confirm category change",
            f"{action.title()} '{source}' into '{target}'?\n\n"
            f"This changes the category for {count} known article(s) and may change category-based prices."
            f"{warning}",
            icon="warning" if conflicts else "question",
            parent=self,
        ):
            return
        try:
            prezzi_logic.rename_category(source, target)
        except (OSError, ValueError) as exc:
            logger.exception("Categories: couldn't rename or merge %r", source)
            messagebox.showerror("Categories", f"Couldn't change the category:\n{exc}", parent=self)
            return
        self._apply_category_change()

    def _undo_category_change(self):
        selected = self._category_changes.selection()
        if not selected:
            messagebox.showinfo("Categories", "Select a change to undo first.", parent=self)
            return
        category = selected[0]
        if not messagebox.askyesno(
            "Undo category change", f"Make '{category}' a category of its own again, with its articles?", parent=self,
        ):
            return
        try:
            prezzi_logic.restore_category(category)
        except (OSError, ValueError) as exc:
            logger.exception("Categories: couldn't undo the change of %r", category)
            messagebox.showerror("Categories", f"Couldn't undo the change:\n{exc}", parent=self)
            return
        self._apply_category_change()

    @auth.requires("can_delete")
    def _delete_category(self):
        selected = self._category_tree.selection()
        if not selected:
            messagebox.showinfo("Categories", "Select a category first.", parent=self)
            return
        category = selected[0]
        count = prezzi_logic.category_article_counts(
            getattr(self._prezzi_tab, "prezzi_df", None)
        ).get(category, 0)
        if not messagebox.askyesno(
            "Delete category",
            f"Remove '{category}'?\n\n"
            f"{count} known article(s) will be left without this category. "
            "They may need review and will no longer inherit this category's prices.",
            parent=self,
        ):
            return
        try:
            prezzi_logic.delete_category(category)
        except (OSError, ValueError) as exc:
            logger.exception("Categories: couldn't delete %r", category)
            messagebox.showerror("Categories", f"Couldn't delete the category:\n{exc}", parent=self)
            return
        self._apply_category_change()

    def _refresh_category_review(self):
        """Refill the review table with the articles whose category is still undecided (article, description, customer, colours, suggestion, evidence) from the loaded Listini."""
        if not hasattr(self, "_review_tree"):
            return
        df = getattr(self._prezzi_tab, "prezzi_df", None)
        table = prezzi_logic.category_review_table(df)
        self._review_tree.delete(*self._review_tree.get_children())
        for row in table.itertuples(index=False):
            self._review_tree.insert("", "end", iid=row.articolo, values=[
                row.articolo, row.descrizione, row.customer, row.colori,
                row.suggestion, row.evidence or "",
            ])
        if df is None or getattr(df, "empty", True):
            self._review_status.set(
                "Load a Listini file in the Prezzi tab to see articles that still need a Category."
            )
        elif table.empty:
            self._review_status.set("No articles need review.")
        else:
            self._review_status.set(
                f"{len(table)} article(s) have no Category. Select an article and assign a category. "
                "A suggestion is prefilled when the price evidence points to one category."
            )
        self._review_category.configure(values=prezzi_logic.known_categories(df))
        self._override_tree.delete(*self._override_tree.get_children())
        for article, category in sorted(prezzi_logic.load_category_overrides().items()):
            self._override_tree.insert("", "end", iid=article, values=[article, category])
        self._refresh_category_management()

    def _on_review_select(self, _event=None):
        selected = self._review_tree.selection()
        if selected:
            self._review_category.set(self._review_tree.set(selected[0], "suggestion"))

    @auth.requires("can_edit")
    def _assign_category(self):
        """Assign the typed/chosen category to the selected article as a manual override, then refresh the review and the Prezzi page."""
        selected = self._review_tree.selection()
        if not selected:
            messagebox.showinfo("Category Review", "Select an article first.", parent=self)
            return
        article = selected[0]
        category = self._review_category.get().strip()
        if not category:
            messagebox.showwarning("Category Review", "Choose or type a category.", parent=self)
            return
        warning = prezzi_logic.override_warning(article, category)
        if warning and not messagebox.askyesno(
            "Check this category", f"{warning}\n\nAssign it anyway?", parent=self,
        ):
            return
        known = {name.casefold() for name in prezzi_logic.known_categories()}
        if category.casefold() not in known and not messagebox.askyesno(
            "New category", f"'{category}' is not an existing category.\n\nCreate it for {article}?",
            parent=self,
        ):
            return
        try:
            prezzi_logic.save_category_override(article, category)
        except (OSError, ValueError) as exc:
            logger.exception("Category Review: couldn't save the assignment")
            messagebox.showerror("Category Review", f"Couldn't save the assignment:\n{exc}", parent=self)
            return
        self._apply_category_change()

    @auth.requires("can_delete")
    def _remove_override(self):
        """After a confirmation, remove the manual category of the selected article and refresh."""
        selected = self._override_tree.selection()
        if not selected:
            return
        article = selected[0]
        if not messagebox.askyesno(
            "Remove assignment", f"Remove the manual category for {article}?", parent=self,
        ):
            return
        try:
            prezzi_logic.remove_category_override(article)
        except OSError as exc:
            logger.exception("Category Review: couldn't remove the assignment")
            messagebox.showerror("Category Review", f"Couldn't remove the assignment:\n{exc}", parent=self)
            return
        self._apply_category_change()

    def _apply_category_change(self):
        self._refresh_category_management()
        self._refresh_category_review()
        self._on_data_changed()
        if self._prezzi_tab is not None:
            self._prezzi_tab.reapply_categories(on_done=self._refresh_category_review)
            return
        self._refresh_category_review()
