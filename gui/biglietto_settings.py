"""The "Biglietto…" window of a Biglietti customer page: what the Excel contains and what the ticket prints.

Two pages, both for ONE customer and independent of the other customers' pages:

1. **Excel columns** -- every column of the customer's sheet is Shown, kept Empty (the header stays, the cells are blank) or
   Removed, and can be dragged into order.  A column that is removed or kept empty is NOT printed on the ticket either.
2. **Biglietto** -- the customer's Word template (chosen here, per customer) drawn as its table.  The template, with
   everything printed on it, never changes; the planner decides which field is printed in which print place: clear a
   place, put another field in it, move a field to another place, and choose the fields of the top line and their order.
   The layout is used for every ticket of the order.

Saving writes utility.column_selection (page 1) and exporters.biglietti.ticket_layout (page 2).  Nothing is stored before.
"""
from __future__ import annotations

from utility import auth
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from exporters.biglietti.ticket_layout import (
    HEADER_PLACE, TicketLayout, available_places, default_layout, load_layout, printable_fields, read_template_grid,
    save_layout,
)
from exporters.column_catalog import dependency_notes, page_spec
from utility import column_selection
from utility.column_selection import BIGLIETTI_SHEET_NAMES
from utility.utils import bind_escape_to_close, keep_window_on_top

SHOW, EMPTY, REMOVE = "show", "empty", "remove"
STATE_TEXT = {SHOW: "✔ Show", EMPTY: "◌ Empty", REMOVE: "✖ Remove"}
NO_FIELD = "— nothing —"
OFF_MARK = " (off)"
MAX_WARNING_LINES = 12


class BigliettoSettings(tk.Toplevel):
    """The window (see the module docstring)."""

    def __init__(self, parent: tk.Misc, kind: str, template_path: Path | None = None,
                 on_saved: Callable[[], None] | None = None,
                 on_template_changed: Callable[[str, Path], None] | None = None) -> None:
        super().__init__(parent)
        self.kind = kind
        self.page_key = f"biglietti_{kind}"
        self.customer = BIGLIETTI_SHEET_NAMES[self.page_key]
        self._spec = page_spec(self.page_key)
        self._on_saved = on_saved
        self._on_template_changed = on_template_changed
        self.template_path: Path | None = Path(template_path) if template_path else None

        # page 1 state: sheet -> {label: state} and the order of the labels
        choice = column_selection.load_hidden(self.page_key)
        self._states: dict[str, dict[str, str]] = {}
        self._order: dict[str, list[str]] = {}
        for sheet in self._spec.sheets:
            picked = choice.get(sheet.title, column_selection.SheetChoice())
            labels = list(picked.order) + [l for l in sheet.labels if l not in picked.order]
            labels = [l for l in labels if l in sheet.labels]
            self._order[sheet.title] = labels
            self._states[sheet.title] = {
                label: REMOVE if label in picked else (EMPTY if label in picked.empty else SHOW) for label in sheet.labels}
        # page 2 state
        layout = load_layout(self.customer)
        self._cells: dict[tuple[int, int], str] = dict(layout.cells)
        self._header: list[str] = list(layout.header)
        self._separator = layout.separator
        self._grid_widgets: dict[tuple[int, int], tuple[tk.StringVar, ttk.Combobox]] = {}
        self._trees: dict[str, ttk.Treeview] = {}
        self._drag_item: str | None = None

        self.title(f"Biglietto — {self._spec.title}")
        # never taller than the screen: the Save / Close buttons must stay reachable
        height = min(680, self.winfo_screenheight() - 120)
        self.minsize(760, min(480, height))
        self.geometry(f"900x{height}")
        bind_escape_to_close(self)
        keep_window_on_top(self)
        self._build()
        self.transient(parent.winfo_toplevel())

    # ------------------------------------------------------------------------------- what the ticket may print
    @property
    def sheet_title(self) -> str:
        return self._spec.sheets[0].title

    def states(self) -> dict[str, str]:
        """{label: Show/Empty/Remove} of the customer's Excel sheet."""
        return dict(self._states[self.sheet_title])

    def offered_fields(self) -> list[str]:
        """The fields the ticket can print: the Excel columns that are Shown, in the chosen order (a removed or empty
        column is never printed, so it is not offered)."""
        shown = {label for label, state in self._states[self.sheet_title].items() if state == SHOW}
        printable = set(printable_fields(self.customer))
        return [label for label in self._order[self.sheet_title] if label in shown and label in printable]

    # ---------------------------------------------------------------------------------------------- build
    def _build(self) -> None:
        root = ttk.Frame(self, padding=10)
        root.pack(fill="both", expand=True)
        ttk.Label(root, text=f"{self._spec.title}: Excel columns and Biglietto", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        # Packed before the notebook, so a small window shrinks the pages and never pushes the buttons out.
        bar = ttk.Frame(root)
        bar.pack(side="bottom", fill="x")
        self._book = ttk.Notebook(root)
        self._book.pack(fill="both", expand=True, pady=(6, 8))
        self._excel_page = ttk.Frame(self._book, padding=8)
        ticket_tab = ttk.Frame(self._book)
        self._book.add(self._excel_page, text="1. Excel columns")
        self._book.add(ticket_tab, text="2. Biglietto")
        self._ticket_page = self._scrollable(ticket_tab)
        self._build_excel_page()
        self._build_ticket_page()
        ttk.Button(bar, text="Save", command=self.save, width=12).pack(side="right")
        ttk.Button(bar, text="Close", command=self.destroy, width=10).pack(side="right", padx=(0, 8))
        ttk.Button(bar, text="Reset all", command=self._reset_all, width=10).pack(side="left")

    # ------------------------------------------------------------------------------------- scrolling (page 2)
    def _scrollable(self, parent: ttk.Frame) -> ttk.Frame:
        """A frame inside ``parent`` with a vertical scrollbar and mouse-wheel scrolling."""
        background = ttk.Style(self).lookup("TFrame", "background") or self.cget("background")
        canvas = tk.Canvas(parent, highlightthickness=0, borderwidth=0, background=background)
        scroll = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set, yscrollincrement=20)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        body = ttk.Frame(canvas, padding=8)
        window = canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        self._ticket_canvas = canvas
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind(event, self._on_wheel)
        return body

    def _on_wheel(self, event) -> str:
        canvas = self._ticket_canvas
        if canvas.winfo_ismapped() and canvas.yview() != (0.0, 1.0):
            up = getattr(event, "num", None) == 4 or getattr(event, "delta", 0) > 0
            canvas.yview_scroll(-3 if up else 3, "units")
        return "break"          # nothing behind this window scrolls with it

    def _keep_value_on_wheel(self, box: ttk.Combobox) -> None:
        """Tk changes a combobox's value on the wheel: here the wheel only scrolls the page."""
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            box.bind(event, self._on_wheel)

    # ----------------------------------------------------------------------------------------- page 1: Excel
    def _build_excel_page(self) -> None:
        ttk.Label(self._excel_page, text="Click the state of a column to change it: Show → Empty → Remove. Drag a column (or use "
                                         "▲ ▼) to reorder it. A removed or empty column is not printed on the Biglietto.",
                  wraplength=820, justify="left", foreground="#475569").pack(anchor="w", pady=(0, 6))
        book = ttk.Notebook(self._excel_page)
        book.pack(fill="both", expand=True)
        for index, sheet in enumerate(self._spec.sheets):
            frame = ttk.Frame(book, padding=6)
            book.add(frame, text=sheet.title)
            tree = ttk.Treeview(frame, columns=("state", "column"), show="headings", selectmode="extended", height=16)
            tree.heading("state", text="State")
            tree.heading("column", text="Column")
            tree.column("state", width=110, stretch=False)
            tree.column("column", width=360)
            scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
            tree.configure(yscrollcommand=scroll.set)
            tree.pack(side="left", fill="both", expand=True)
            scroll.pack(side="left", fill="y")
            side = ttk.Frame(frame)
            side.pack(side="left", fill="y", padx=(8, 0))
            ttk.Button(side, text="▲", width=4, command=lambda t=sheet.title: self._nudge(t, -1)).pack(pady=2)
            ttk.Button(side, text="▼", width=4, command=lambda t=sheet.title: self._nudge(t, 1)).pack(pady=2)
            ttk.Button(side, text="Show all", width=9, command=lambda t=sheet.title: self._show_all(t)).pack(pady=(12, 2))
            tree.bind("<ButtonPress-1>", lambda e, t=sheet.title: self._press(e, t))
            tree.bind("<B1-Motion>", self._drag)
            self._trees[sheet.title] = tree
            self._fill_tree(sheet.title)

    def _allowed_states(self, sheet_title: str) -> tuple[str, ...]:
        return (SHOW, EMPTY, REMOVE) if sheet_title == self.sheet_title else (SHOW, REMOVE)

    def _fill_tree(self, sheet_title: str) -> None:
        tree = self._trees[sheet_title]
        tree.delete(*tree.get_children())
        sheet = next(s for s in self._spec.sheets if s.title == sheet_title)
        for label in self._order[sheet_title]:
            printed = " 🖨" if label in sheet.ticket else ""
            tree.insert("", "end", iid=label, values=(STATE_TEXT[self._states[sheet_title][label]], label + printed))

    def set_state(self, sheet_title: str, label: str, state: str) -> None:
        if state not in self._allowed_states(sheet_title):
            raise ValueError(f"'{state}' is not available for the {sheet_title} sheet")
        self._states[sheet_title][label] = state
        if sheet_title in self._trees and self._trees[sheet_title].exists(label):
            self._trees[sheet_title].set(label, "state", STATE_TEXT[state])
        if sheet_title == self.sheet_title:
            self._refresh_ticket_page()

    def _cycle(self, sheet_title: str, label: str) -> None:
        allowed = self._allowed_states(sheet_title)
        current = self._states[sheet_title][label]
        self.set_state(sheet_title, label, allowed[(allowed.index(current) + 1) % len(allowed)])

    def _show_all(self, sheet_title: str) -> None:
        for label in list(self._states[sheet_title]):
            self.set_state(sheet_title, label, SHOW)

    def _press(self, event, sheet_title: str) -> None:
        tree = self._trees[sheet_title]
        item = tree.identify_row(event.y)
        self._drag_item = item or None
        if item and tree.identify_column(event.x) == "#1":
            self._cycle(sheet_title, item)
            self._drag_item = None

    def _drag(self, event) -> None:
        if not self._drag_item:
            return
        tree = event.widget
        target = tree.identify_row(event.y)
        if target and target != self._drag_item:
            tree.move(self._drag_item, "", tree.index(target))
            tree.selection_set(self._drag_item)
            sheet_title = next(t for t, widget in self._trees.items() if widget is tree)
            self._order[sheet_title] = list(tree.get_children(""))
            if sheet_title == self.sheet_title:
                self._refresh_ticket_page()

    def _nudge(self, sheet_title: str, step: int) -> None:
        tree = self._trees[sheet_title]
        for item in tree.selection():
            tree.move(item, "", max(0, tree.index(item) + step))
        self._order[sheet_title] = list(tree.get_children(""))
        if sheet_title == self.sheet_title:
            self._refresh_ticket_page()

    # ------------------------------------------------------------------------------------- page 2: Biglietto
    def _build_ticket_page(self) -> None:
        top = ttk.Frame(self._ticket_page)
        top.pack(fill="x")
        ttk.Button(top, text="📄 Select Forma Biglietti…", command=self._pick_template, width=26).pack(side="left")
        self._template_label = ttk.Label(top, text="", anchor="w", foreground="#475569")
        self._template_label.pack(side="left", padx=(10, 0), fill="x", expand=True)
        ttk.Label(self._ticket_page, wraplength=820, justify="left", foreground="#475569",
                  text="The Biglietto itself stays as it is in the template. Choose what is printed in each place (a white "
                       "box): pick a field, pick “— nothing —” to clear it, or pick a field that is printed elsewhere to "
                       "move it here.").pack(anchor="w", pady=(6, 6))
        head = ttk.LabelFrame(self._ticket_page, text=" Top line (in this order) ", padding=6)
        head.pack(fill="x", pady=(0, 6))
        self._header_list = tk.Listbox(head, height=4, exportselection=False)
        self._header_list.pack(side="left", fill="x", expand=True)
        buttons = ttk.Frame(head)
        buttons.pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="▲", width=4, command=lambda: self._move_header(-1)).grid(row=0, column=0, padx=2)
        ttk.Button(buttons, text="▼", width=4, command=lambda: self._move_header(1)).grid(row=0, column=1, padx=2)
        ttk.Button(buttons, text="✖ Remove", width=10, command=self._remove_header).grid(row=0, column=2, padx=2)
        self._header_add = ttk.Combobox(buttons, state="readonly", width=18)
        self._header_add.grid(row=1, column=0, columnspan=2, pady=(4, 0))
        self._keep_value_on_wheel(self._header_add)
        ttk.Button(buttons, text="Add", width=10, command=self._add_header).grid(row=1, column=2, pady=(4, 0), padx=2)
        ttk.Label(head, text=f"joined with “{self._separator.strip() or self._separator}”", foreground="#64748B").pack(side="left", padx=8)
        self._grid_frame = ttk.Frame(self._ticket_page)
        self._grid_frame.pack(fill="both", expand=True)
        self._refresh_ticket_page()

    def _pick_template(self) -> None:
        path = filedialog.askopenfilename(title=f"Select Forma Biglietti ({self.customer})",
                                          filetypes=[("Word document", "*.docx"), ("All files", "*.*")], parent=self)
        if path:
            self.set_template(Path(path))

    def set_template(self, path: Path) -> None:
        self.template_path = Path(path)
        if self._on_template_changed:
            self._on_template_changed(self.kind, self.template_path)
        self._refresh_ticket_page()

    def _refresh_ticket_page(self) -> None:
        if not hasattr(self, "_grid_frame"):
            return
        self._template_label.config(text=str(self.template_path) if self.template_path else "No template selected")
        offered = self.offered_fields()
        self._header_add.config(values=offered)
        self._header_list.delete(0, "end")
        for label in self._header:
            self._header_list.insert("end", label + (OFF_MARK if label not in offered else ""))
        for child in self._grid_frame.winfo_children():
            child.destroy()
        self._grid_widgets.clear()
        if not self.template_path or not Path(self.template_path).is_file():
            ttk.Label(self._grid_frame, text="Select the Biglietti template (Word) to see its print places.",
                      foreground="#64748B").pack(pady=20)
            return
        try:
            grid = read_template_grid(self.template_path)
        except Exception as exc:  # noqa: BLE001 -- shown, never raised from a widget callback
            ttk.Label(self._grid_frame, text=f"This template cannot be read: {exc}", foreground="#B91C1C").pack(pady=20)
            return
        places = available_places(grid, TicketLayout(self._cells, tuple(self._header)))
        values = [NO_FIELD] + offered
        for row in grid:
            column = 0
            for cell in row:
                place = (cell.row, cell.cell)
                if place == HEADER_PLACE:
                    ttk.Label(self._grid_frame, text="(top line)", relief="solid", anchor="center", background="#E0F2FE").grid(
                        row=cell.row - 1, column=column, columnspan=cell.span, sticky="nsew", padx=1, pady=1, ipady=4)
                elif place in places:
                    var = tk.StringVar(value=self._place_text(place, offered))
                    box = ttk.Combobox(self._grid_frame, textvariable=var, values=values, state="readonly", width=16)
                    box.grid(row=cell.row - 1, column=column, columnspan=cell.span, sticky="nsew", padx=1, pady=1)
                    box.bind("<<ComboboxSelected>>", lambda _e, p=place, v=var: self.set_place(p, v.get()))
                    self._keep_value_on_wheel(box)
                    self._grid_widgets[place] = (var, box)
                else:
                    ttk.Label(self._grid_frame, text=cell.text, relief="solid", anchor="center", background="#F1F5F9",
                              wraplength=130).grid(row=cell.row - 1, column=column, columnspan=cell.span, sticky="nsew",
                                                   padx=1, pady=1, ipady=4)
                column += cell.span
        for column in range(12):
            self._grid_frame.columnconfigure(column, weight=1)

    def _place_text(self, place: tuple[int, int], offered: list[str]) -> str:
        label = self._cells.get(place, "")
        if not label:
            return NO_FIELD
        return label if label in offered else label + OFF_MARK

    # --- editing the layout (also what the tests drive)
    def set_place(self, place: tuple[int, int], value: str) -> None:
        """Put a field in a print place (``NO_FIELD`` clears it).  A field printed in another place moves here."""
        label = "" if value in ("", NO_FIELD) else value.replace(OFF_MARK, "")
        if label:
            for other, current in list(self._cells.items()):
                if other != place and current == label:
                    self._cells[other] = ""
        self._cells[place] = label
        self._refresh_ticket_page()

    def cells(self) -> dict[tuple[int, int], str]:
        return dict(self._cells)

    def header_fields(self) -> list[str]:
        return list(self._header)

    def _selected_header(self) -> int | None:
        picked = self._header_list.curselection()
        return picked[0] if picked else None

    def _move_header(self, step: int) -> None:
        index = self._selected_header()
        if index is None or not 0 <= index + step < len(self._header):
            return
        self._header[index], self._header[index + step] = self._header[index + step], self._header[index]
        self._refresh_ticket_page()
        self._header_list.selection_set(index + step)

    def _remove_header(self) -> None:
        index = self._selected_header()
        if index is not None:
            del self._header[index]
            self._refresh_ticket_page()

    def _add_header(self) -> None:
        self.add_header_field(self._header_add.get())

    def add_header_field(self, label: str) -> None:
        if label and label not in self._header:
            self._header.append(label)
            self._refresh_ticket_page()

    def remove_header_field(self, label: str) -> None:
        if label in self._header:
            self._header.remove(label)
            self._refresh_ticket_page()

    def layout(self) -> TicketLayout:
        return TicketLayout(dict(self._cells), tuple(self._header), self._separator)

    # --------------------------------------------------------------------------------------------- actions
    def _reset_all(self) -> None:
        if not messagebox.askyesno("Reset", "Show every column, in the original order, and print the Biglietto the original "
                                            "way?", parent=self):
            return
        for sheet in self._spec.sheets:
            self._order[sheet.title] = list(sheet.labels)
            for label in sheet.labels:
                self._states[sheet.title][label] = SHOW
            self._fill_tree(sheet.title)
        base = default_layout(self.customer)
        self._cells, self._header = dict(base.cells), list(base.header)
        self._refresh_ticket_page()

    def _collect(self) -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, list[str]]]:
        hidden: dict[str, list[str]] = {}
        empty: dict[str, list[str]] = {}
        order: dict[str, list[str]] = {}
        for sheet in self._spec.sheets:
            states = self._states[sheet.title]
            hidden[sheet.title] = [l for l in self._order[sheet.title] if states[l] == REMOVE]
            empty[sheet.title] = [l for l in self._order[sheet.title] if states[l] == EMPTY]
            labels = list(self._order[sheet.title])
            order[sheet.title] = labels if labels != list(sheet.labels) else []
        return hidden, order, empty

    def _warnings(self, hidden: dict[str, list[str]]) -> list[str]:
        notes = dependency_notes(self.page_key)
        return [f"• {sheet} › {label}: {notes[sheet][label]}" for sheet, labels in hidden.items() for label in labels
                if label in notes.get(sheet, {})]

    @auth.requires("can_edit")
    def save(self) -> bool:
        hidden, order, empty = self._collect()
        for index, sheet in enumerate(self._spec.sheets):
            if len(hidden[sheet.title]) >= len(sheet.labels):
                self._book.select(self._excel_page)
                messagebox.showwarning("Columns", f"Keep at least one column in “{sheet.title}”.", parent=self)
                return False
        lines = self._warnings(hidden)
        if lines:
            shown = lines[:MAX_WARNING_LINES]
            if len(lines) > len(shown):
                shown.append(f"… and {len(lines) - len(shown)} more.")
            if not messagebox.askyesno("Columns used elsewhere", "Removing these columns has consequences:\n\n" + "\n".join(shown)
                                       + "\n\nSave anyway?", icon="warning", parent=self):
                return False
        column_selection.save_hidden(self.page_key, hidden, order, empty)
        save_layout(self.customer, self.layout())
        if self._on_saved:
            self._on_saved()
        self.destroy()
        return True


def biglietto_button(parent: tk.Misc, kind: str, get_template: Callable[[], Path | None],
                     on_template_changed: Callable[[str, Path], None], width: int = 18) -> ttk.Button:
    """A "🧾 Biglietto…" button that opens the window of customer page ``kind`` (the caller places it)."""
    return ttk.Button(parent, text="🧾 Biglietto…", width=width,
                      command=lambda: BigliettoSettings(parent, kind, get_template(), on_template_changed=on_template_changed))
