"""The Biglietto layout: what each customer's ticket prints in which place of its (fixed) Word template, the Excel column
states (show / empty / remove) and the rule that a column removed from the Excel is never printed on the ticket."""
import tkinter as tk
from datetime import datetime
from types import SimpleNamespace

import openpyxl
import pytest
from docx import Document

from exporters.biglietti import ticket_layout as tl
from exporters.biglietti.excel_writer import TICKET_CELL_COLUMNS, export_workbook
from exporters.biglietti.records import OrderRecord
from exporters.biglietti.word_writer import export_word
from utility import column_selection
from utility.column_selection import SheetChoice


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(column_selection, "COLUMN_SELECTION_FILE", tmp_path / "column_selection.json")
    monkeypatch.setattr(tl, "TICKET_LAYOUT_FILE", tmp_path / "ticket_layout.json")


def _template(path, free=((3, 3),)):
    """A Biglietti with printed labels (Lrc) everywhere except the print places and the cells listed in ``free``."""
    document = Document()
    table = document.add_table(rows=11, cols=4)
    places = set(TICKET_CELL_COLUMNS) | {(1, 2)} | set(free)
    for r, row in enumerate(table.rows, start=1):
        for c, cell in enumerate(row.cells, start=1):
            cell.text = "" if (r, c) in places else f"L{r}{c}"
    document.save(path)
    return path


def _record(**kw):
    base = dict(customer_code="3004", customer_name="MED CO", article="C010877S", description="d", additional_raw="PG-1-PM-X",
                color_code="598", color_name="BLENDA", order_no="5481", order_row="1", colored_batch="160342", raw_batch="160327",
                quantity_cones=6, dispo="D-00505641-001", bagno="T1968", delivery=datetime(2027, 1, 18), title="0070 120.00 2",
                machine="11", commento="PM-X", formato="7777", kg=3, vmm22=49.25, cliente_med="CASEY", partita_med="12", raw_weight=None)
    base.update(kw)
    return OrderRecord(**base)


def _ticket(path):
    return [[c.text for c in row.cells] for row in Document(path).tables[0].rows]


def _print(tmp_path, record, layouts=None, hidden=None, name="t.docx"):
    export_word(tmp_path / name, _template(tmp_path / "tpl.docx"), [record], layouts=layouts, hidden_columns=hidden)
    return _ticket(tmp_path / name)


# ------------------------------------------------------------------ storage
def test_the_default_layout_is_the_ticket_as_it_has_always_been():
    layout = tl.load_layout("MED")
    assert dict(layout.cells) == TICKET_CELL_COLUMNS
    assert layout.header == ("Cliente", "Commento", "POLMON", "Cliente MED") and layout.separator == "-"
    assert tl.load_layout("EL_KAMAL").header == ("Cliente", "Consegna") and tl.load_layout("EL_KAMAL").separator == " - "


def test_only_what_the_planner_changed_is_stored_and_a_default_layout_stores_nothing(tmp_path):
    layout = tl.load_layout("ELVY")
    cells = dict(layout.cells)
    cells[(2, 4)] = ""
    cells[(3, 3)] = "Articolo"
    tl.save_layout("ELVY", tl.TicketLayout(cells, ("Cliente",), layout.separator))
    import json
    assert json.loads((tmp_path / "ticket_layout.json").read_text(encoding="utf-8")) == {
        "ELVY": {"cells": {"2,4": "", "3,3": "Articolo"}, "header": ["Cliente"]}}
    assert tl.load_layout("ELVY").cells[(3, 3)] == "Articolo" and tl.load_layout("MED").cells == TICKET_CELL_COLUMNS   # per customer
    tl.reset_layout("ELVY")
    assert not (tmp_path / "ticket_layout.json").read_text(encoding="utf-8").strip("{}\n ")
    assert tl.load_layout("ELVY").cells == TICKET_CELL_COLUMNS


def test_a_damaged_layout_file_never_stops_a_print(tmp_path):
    (tmp_path / "ticket_layout.json").write_text("{not json", encoding="utf-8")
    assert dict(tl.load_layout("MED").cells) == TICKET_CELL_COLUMNS


# ------------------------------------------------------------------ the template and the print
def test_the_template_grid_tells_the_print_places_from_the_printed_labels(tmp_path):
    grid = tl.read_template_grid(_template(tmp_path / "t.docx"))
    cell = {(c.row, c.cell): c for row in grid for c in row}
    assert cell[(2, 1)].text == "L21" and not cell[(2, 1)].free
    assert cell[(3, 3)].free and cell[(2, 2)].free
    places = tl.available_places(grid, tl.load_layout("MED"))
    assert (3, 3) in places and (2, 2) in places and (2, 1) not in places


def test_the_default_layout_prints_the_known_ticket(tmp_path):
    ticket = _print(tmp_path, _record())
    assert ticket[0][1] == "MED-PM-X-CASEY"
    assert (ticket[1][1], ticket[1][2], ticket[1][3]) == ("0070 120.00 2", "7777", "C010877S")
    assert ticket[2][1] == "160327" and ticket[4][1] == "160342" and ticket[5][2] == "Ordine. 5481"
    assert ticket[10][2] == "VMM22( 49.25 )Kg" and ticket[1][0] == "L21"          # the printed labels never change


def test_a_field_can_be_cleared_changed_or_moved_and_the_template_stays_as_it_is(tmp_path):
    base = tl.load_layout("MED")
    cells = dict(base.cells)
    cells[(2, 4)] = ""                  # clear Articolo
    cells[(3, 3)] = "Articolo"          # ... and print it in a free place instead (moved)
    cells[(2, 2)] = "Formato"           # change what a place prints
    cells[(2, 3)] = "Titolo"
    ticket = _print(tmp_path, _record(), layouts={"3004": tl.TicketLayout(cells, base.header, base.separator)})
    assert (ticket[1][1], ticket[1][2], ticket[1][3]) == ("7777", "0070 120.00 2", "")
    assert ticket[2][2] == "C010877S"
    assert ticket[1][0] == "L21" and ticket[2][0] == "L31" and ticket[2][3] == "L34"        # the printed labels are untouched


def test_the_top_line_takes_the_chosen_fields_in_the_chosen_order(tmp_path):
    base = tl.load_layout("MED")
    layout = tl.TicketLayout(dict(base.cells), ("Commento", "Cliente"), base.separator)
    assert _print(tmp_path, _record(), layouts={"3004": layout})[0][1] == "PM-X-MED"
    layout = tl.TicketLayout(dict(base.cells), ("Cliente", "Consegna"), " - ")
    assert _print(tmp_path, _record(), layouts={"3004": layout})[0][1] == "MED - 18/01/2027"


def test_a_layout_that_prints_where_the_template_has_no_cell_says_so(tmp_path):
    base = tl.load_layout("MED")
    cells = dict(base.cells)
    cells[(20, 1)] = "Titolo"
    with pytest.raises(ValueError, match="row 20"):
        _print(tmp_path, _record(), layouts={"3004": tl.TicketLayout(cells, base.header, base.separator)})


def test_the_saved_layout_of_each_customer_is_the_one_printed(tmp_path):
    base = tl.load_layout("EL_KAMAL")
    cells = dict(base.cells)
    cells[(2, 4)] = ""
    tl.save_layout("EL_KAMAL", tl.TicketLayout(cells, base.header, base.separator))
    kamal = _print(tmp_path, _record(customer_code="3019", customer_name="EL KAMAL"), name="k.docx")
    med = _print(tmp_path, _record(), name="m.docx")
    assert kamal[1][3] == "" and med[1][3] == "C010877S"


# ------------------------------------------------------------------ removed / empty columns are never printed
@pytest.mark.parametrize("state", ["removed", "empty"])
def test_a_column_removed_or_emptied_in_the_excel_is_not_printed_on_the_biglietto(tmp_path, state):
    record = _record()
    choice = SheetChoice(("VMM22", "Articolo")) if state == "removed" else SheetChoice(empty=("VMM22", "Articolo"))
    column_selection.save_hidden("biglietti_med", {"MED": choice}, {}, {"MED": choice.empty})
    hidden = column_selection.ticket_hidden_by_customer_code()
    assert {"VMM22", "Articolo"} <= hidden["3004"]
    ticket = _print(tmp_path, record, hidden=hidden)
    assert ticket[10][2] == "" and ticket[1][3] == ""                        # VMM22 and Articolo are not printed
    assert ticket[1][1] == "0070 120.00 2" and ticket[2][1] == "160327"      # the rest is
    export_workbook(tmp_path / "m.xlsx", [record], [], customer="MED", hidden_columns={"MED": choice})
    header = [c.value for c in openpyxl.load_workbook(tmp_path / "m.xlsx")["MED"][1]]
    assert ("VMM22" not in header and "Articolo" not in header) if state == "removed" else ("VMM22" in header and "Articolo" in header)


def test_a_field_printed_in_a_moved_place_is_still_not_printed_when_its_column_is_removed(tmp_path):
    base = tl.load_layout("MED")
    cells = dict(base.cells)
    cells[(2, 4)], cells[(3, 3)] = "", "Articolo"
    column_selection.save_hidden("biglietti_med", {"MED": ["Articolo"]})
    ticket = _print(tmp_path, _record(), layouts={"3004": tl.TicketLayout(cells, base.header, base.separator)},
                    hidden=column_selection.ticket_hidden_by_customer_code())
    assert ticket[2][2] == "" and ticket[1][3] == ""


def test_the_top_line_leaves_out_a_removed_column(tmp_path):
    column_selection.save_hidden("biglietti_med", {"MED": ["Commento"]})
    ticket = _print(tmp_path, _record(), hidden=column_selection.ticket_hidden_by_customer_code())
    assert ticket[0][1] == "MED-CASEY"


def test_vmm22_is_never_on_a_kamal_ticket_because_its_excel_has_no_such_column(tmp_path):
    ticket = _print(tmp_path, _record(customer_code="3019", customer_name="EL KAMAL"),
                    hidden=column_selection.ticket_hidden_by_customer_code())
    assert ticket[10][2] == ""
    assert "VMM22" not in tl.printable_fields("EL_KAMAL")


def test_el_kamal_starts_with_rocche_and_kg_empty_and_a_saved_choice_replaces_it():
    assert column_selection.load_hidden("biglietti_el_kamal")["EL_KAMAL"].empty == ("Rocche", "KG")
    assert {"Rocche", "KG"} <= column_selection.ticket_hidden_by_customer_code()["3019"]
    column_selection.save_hidden("biglietti_el_kamal", {}, {}, {})             # "show everything" is a choice too
    assert column_selection.load_hidden("biglietti_el_kamal") == {}
    assert not ({"Rocche", "KG"} & column_selection.ticket_hidden_by_customer_code()["3019"])
    column_selection.reset("biglietti_el_kamal")
    assert column_selection.load_hidden("biglietti_el_kamal")["EL_KAMAL"].empty == ("Rocche", "KG")


def test_the_picker_marks_what_the_layout_prints():
    base = tl.load_layout("ELVY")
    cells = dict(base.cells)
    cells[(2, 4)] = ""
    tl.save_layout("ELVY", tl.TicketLayout(cells, base.header, base.separator))
    from exporters.biglietti.ticket_layout import ticket_columns
    assert "Articolo" not in ticket_columns("ELVY") and "Titolo" in ticket_columns("ELVY")


# ------------------------------------------------------------------ the window
@pytest.fixture
def root():
    try:
        window = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    yield window
    window.destroy()


def _window(root, tmp_path, kind="med", **kw):
    from gui.biglietto_settings import BigliettoSettings
    return BigliettoSettings(root, kind, _template(tmp_path / "tpl.docx"), **kw)


def test_the_window_shows_the_three_states_and_offers_only_the_shown_columns(root, tmp_path):
    win = _window(root, tmp_path)
    assert set(win.states().values()) == {"show"} and "VMM22" in win.offered_fields()
    win.set_state("MED", "VMM22", "empty")
    win.set_state("MED", "Articolo", "remove")
    assert "VMM22" not in win.offered_fields() and "Articolo" not in win.offered_fields()     # not offered: never printed
    with pytest.raises(ValueError):
        win.set_state("Filato x Tinturia", "Peso", "empty")                                    # the raw-yarn sheet has no "empty"
    win.destroy()


def test_a_click_on_a_state_cycles_show_empty_remove(root, tmp_path):
    win = _window(root, tmp_path)
    win._cycle("MED", "KG")
    assert win.states()["KG"] == "empty"
    win._cycle("MED", "KG")
    assert win.states()["KG"] == "remove"
    win._cycle("MED", "KG")
    assert win.states()["KG"] == "show"
    win.destroy()


def test_saving_writes_the_columns_and_the_layout_per_customer(root, tmp_path, monkeypatch):
    from gui import biglietto_settings as bs
    monkeypatch.setattr(bs.messagebox, "askyesno", lambda *a, **k: True)
    saved = []
    win = _window(root, tmp_path, on_saved=lambda: saved.append(1))
    win.set_state("MED", "VMM22", "remove")
    win.set_state("MED", "Prezzo", "empty")
    win.set_place((2, 4), bs.NO_FIELD)                 # clear Articolo
    win.set_place((3, 3), "Formato")                   # Formato moves from (2,3) to the free place (3,3)
    win.remove_header_field("POLMON")
    assert win.cells()[(2, 3)] == "" and win.cells()[(3, 3)] == "Formato"
    assert win.save() is True and saved == [1]
    choice = column_selection.load_hidden("biglietti_med")["MED"]
    assert "VMM22" in choice and choice.empty == ("Prezzo",)
    layout = tl.load_layout("MED")
    assert layout.cells[(2, 4)] == "" and layout.cells[(3, 3)] == "Formato" and "POLMON" not in layout.header
    assert tl.load_layout("ELVY").cells == TICKET_CELL_COLUMNS                          # other customers untouched
    assert column_selection.load_hidden("biglietti_elvy") == {}


def test_a_field_picked_in_a_place_moves_there_from_its_old_place(root, tmp_path):
    win = _window(root, tmp_path)
    win.set_place((3, 3), "Titolo")
    assert win.cells()[(3, 3)] == "Titolo" and win.cells()[(2, 2)] == ""
    win.destroy()


def test_the_top_line_fields_can_be_added_and_removed(root, tmp_path):
    win = _window(root, tmp_path, kind="elvy")
    win.add_header_field("Consegna")
    assert win.header_fields() == ["Cliente", "Commento", "Consegna"]
    win.remove_header_field("Cliente")
    assert win.header_fields() == ["Commento", "Consegna"]
    win.destroy()


def test_saving_every_column_of_a_sheet_away_is_refused(root, tmp_path, monkeypatch):
    from gui import biglietto_settings as bs
    warned = []
    monkeypatch.setattr(bs.messagebox, "showwarning", lambda *a, **k: warned.append(a))
    win = _window(root, tmp_path)
    for label in list(win.states()):
        win.set_state("MED", label, "remove")
    assert win.save() is False and warned and not (tmp_path / "column_selection.json").exists()
    win.destroy()


def test_the_window_draws_the_template_table_with_its_print_places(root, tmp_path):
    win = _window(root, tmp_path)
    assert (3, 3) in win._grid_widgets and (2, 4) in win._grid_widgets and (2, 1) not in win._grid_widgets
    win.destroy()


def test_a_template_chosen_in_the_window_is_reported_for_that_customer_only(root, tmp_path):
    chosen = []
    win = _window(root, tmp_path, kind="el_kamal", on_template_changed=lambda kind, path: chosen.append((kind, path)))
    other = _template(tmp_path / "other.docx")
    win.set_template(other)
    assert chosen == [("el_kamal", other)] and win.template_path == other
    win.destroy()


# ------------------------------------------------------------------ the page: one template per customer
def _tab_stub(default=None, **own):
    from gui.tabs import biglietti_tab
    stub = SimpleNamespace(template_paths={"elvy": None, "med": None, "el_kamal": None, **own}, _default_template=default,
                           _template_labels={}, _prefs={}, saved=[])
    stub._save_prefs = lambda **kw: stub.saved.append(kw)
    stub._show_template_label = lambda kind: None
    stub.template_for = lambda kind: biglietti_tab.BigliettiTab.template_for(stub, kind)
    stub.set_template_path = lambda path, kind=None: biglietti_tab.BigliettiTab.set_template_path(stub, path, kind)
    return stub


def test_each_customer_has_its_own_template_and_the_default_is_only_a_fallback(tmp_path):
    from gui.tabs import biglietti_tab
    default, med = _template(tmp_path / "d.docx"), _template(tmp_path / "m.docx")
    stub = _tab_stub(default=default)
    biglietti_tab.BigliettiTab.set_template_path(stub, med, "med")
    assert stub.template_for("med") == med and stub.template_for("elvy") == default      # elvy has none of its own
    assert stub.saved == [{"biglietti_template_med": str(med)}]
    stub2 = _tab_stub()
    assert stub2.template_for("elvy") is None
    biglietti_tab.BigliettiTab.set_template_path(stub2, default, "elvy")
    assert stub2.template_for("elvy") == default and stub2.template_for("med") is None   # not tied to the other pages


def test_the_old_kamal_quantities_checkbox_is_gone_from_the_code():
    import inspect
    from gui.tabs import biglietti_tab
    assert not hasattr(biglietti_tab.BigliettiTab, "_pick_template")
    assert "kamal_hide_quantities.get" not in inspect.getsource(biglietti_tab)


def test_show_orders_prints_each_customers_tickets_with_its_own_template(tmp_path):
    from gui.tabs.shared_order_actions import SharedOrdersActionsMixin as Mixin
    elvy_tpl, med_tpl = _template(tmp_path / "e.docx"), _template(tmp_path / "m.docx")
    stub = SimpleNamespace(template_for=lambda kind: {"elvy": elvy_tpl, "med": med_tpl}.get(kind),
                           _template_for_code=None, _customer_name_for_code=None)
    stub._template_for_code = lambda code: Mixin._template_for_code(stub, code)
    stub._customer_name_for_code = lambda code: Mixin._customer_name_for_code(stub, code)
    stub._KIND_BY_CODE = Mixin._KIND_BY_CODE
    records = [_record(customer_code="3009"), _record(customer_code="3004"), _record(customer_code="3009")]
    destination = tmp_path / "Biglietti_Stampati.docx"
    files = Mixin._ticket_files(stub, destination, records)
    assert [(f.name, t.name, len(g)) for f, t, g in files] == [
        ("Biglietti_Stampati_ELVY.docx", "e.docx", 2), ("Biglietti_Stampati_MED.docx", "m.docx", 1)]
    only = Mixin._ticket_files(stub, destination, [records[1]])
    assert [(f.name, t.name) for f, t, _ in only] == [("Biglietti_Stampati.docx", "m.docx")]


@pytest.mark.parametrize("height", [420, 560])
def test_a_short_window_scrolls_the_ticket_page_and_keeps_the_buttons(root, tmp_path, height):
    win = _window(root, tmp_path)
    try:
        win._book.select(1)
        win.minsize(1, 1)
        win.geometry(f"900x{height}")
        root.deiconify()
        for _ in range(5):
            root.update()
        canvas = win._ticket_canvas
        assert canvas.yview()[1] < 1.0                                  # there is something below
        _var, box = next(iter(win._grid_widgets.values()))
        value = box.get()
        box.event_generate("<Button-5>")
        root.update()
        assert canvas.yview()[0] > 0 and box.get() == value             # scrolled, value untouched
        canvas.yview_moveto(1.0)
        root.update()
        assert canvas.yview()[1] == pytest.approx(1.0)

        def buttons(widget):
            for child in widget.winfo_children():
                text = str(getattr(child, "_text", "") or (child.cget("text") if "text" in child.keys() else ""))
                if text in ("Save", "Close"):
                    yield child
                yield from buttons(child)

        found = list(buttons(win))
        assert len(found) == 2
        for button in found:
            assert button.winfo_rooty() + button.winfo_height() <= win.winfo_rooty() + win.winfo_height()
    finally:
        win.destroy()
