"""The Situazione Excel export shows what the table shows: every cell the table fills is filled in Excel too (a Partita such
as '1251B.3' or a date in another written form is never dropped), in the same order and with the same headers."""
import time
import tkinter as tk
from datetime import date, datetime

import openpyxl
import pandas as pd
import pytest

from gui.tabs import situazione_tab as st
from utility import situazione_db


@pytest.fixture
def tab(tmp_path, monkeypatch):
    monkeypatch.setattr(situazione_db, "DB_PATH", tmp_path / "s.db")
    situazione_db.init_db()
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    tab = st.SituazioneTab(root)
    tab._db_restore_scheduled = tab._sources_restore_started = True
    yield root, tab
    root.destroy()


def _row(**values):
    row = {key: "" for key, _h, _t in st.COLUMN_SPEC}
    row.update(cliente="MED", articolo="C010877S", titolo="0070 120.00 2", codice="1043", colore="598", prezzo="0.450",
               prezzo_lisini="5.5", densita="372", ordine="5481", riga="1", data="2026-12-19", delivery_date="2026-12-19",
               consegna="2026-12-30", partita="160342", rocche="12", mc="8", comment="PG-160327-PM-X", bagno="T1968",
               new_comment="Filato", days_in_qc="3", ritardo_consegna="0")
    row.update(values)
    return row


def _export(root, tab, frame, tmp_path, monkeypatch):
    tab.current_df = frame
    tab._render_tree(frame)
    end = time.time() + 5
    while time.time() < end and len(tab.tree.get_children()) < len(frame):
        root.update()
        time.sleep(0.01)
    target = tmp_path / "out.xlsx"
    monkeypatch.setattr(st.filedialog, "asksaveasfilename", lambda **k: str(target))
    monkeypatch.setattr(st.messagebox, "showinfo", lambda *a, **k: None)
    tab._on_export()
    return openpyxl.load_workbook(target).active


def test_the_excel_has_the_columns_of_the_table_in_the_same_order(tab, tmp_path, monkeypatch):
    root, tab = tab
    ws = _export(root, tab, pd.DataFrame([_row()]), tmp_path, monkeypatch)
    assert [c.value for c in ws[1]] == [header for _key, header, _t in st.COLUMN_SPEC]
    assert [tab.tree.heading(c)["text"] for c in tab.tree["columns"]] == [c.value for c in ws[1]]      # headers = the table's headings


def test_a_text_partita_and_other_written_forms_of_a_date_are_not_dropped(tab, tmp_path, monkeypatch):
    root, tab = tab
    frame = pd.DataFrame([_row(partita="1251B.3", data="2026-12-19 00:00:00", consegna="30/12/2026"),
                          _row(partita="52_LOT 1251B.3", consegna="not a date")])
    ws = _export(root, tab, frame, tmp_path, monkeypatch)
    headers = [c.value for c in ws[1]]
    first, second = ([c.value for c in ws[r]] for r in (2, 3))
    at = headers.index
    assert first[at("Partita")] == "1251B.3" and second[at("Partita")] == "52_LOT 1251B.3"
    assert first[at("Data")] == datetime(2026, 12, 19) and first[at("Consegna")] == datetime(2026, 12, 30)
    assert second[at("Consegna")] == "not a date"                          # shown by the table, so kept by the export


def test_no_cell_the_table_fills_is_empty_in_excel(tab, tmp_path, monkeypatch):
    root, tab = tab
    frame = pd.DataFrame([_row(), _row(partita="1251B.3", codice="1044", consegna="2026-12-31")])
    ws = _export(root, tab, frame, tmp_path, monkeypatch)
    for tree_item, excel_row in zip(tab.tree.get_children(), ws.iter_rows(min_row=2)):
        shown = tab.tree.item(tree_item)["values"]
        for value, cell in zip(shown, excel_row):
            if str(value).strip() not in ("", "nan"):
                assert cell.value not in (None, ""), (ws.cell(1, cell.column).value, value)


def test_numbers_and_text_read_the_same_as_the_table(tab, tmp_path, monkeypatch):
    root, tab = tab
    ws = _export(root, tab, pd.DataFrame([_row()]), tmp_path, monkeypatch)
    headers = [c.value for c in ws[1]]
    values = dict(zip(headers, [c.value for c in ws[2]]))
    assert values["Prezzo Ord."] == "0.450" and values["Prezzo Listini"] == "5.5"          # prices keep their written decimals
    assert values["Rocche"] == 12 and values["Densita` (360-390)"] == 372 and values["Riga"] == 1
    assert ws.cell(2, headers.index("Consegna") + 1).number_format == "dd/mm/yyyy"


def test_the_parsers_never_return_a_blank_for_something_the_table_shows():
    assert st.SituazioneTab._to_number("1251B.3") == "1251B.3" and st.SituazioneTab._to_number("128,00") == 128
    assert st.SituazioneTab._to_number("") is None and st.SituazioneTab._to_number("nan") is None
    assert st.SituazioneTab._to_date("30/12/2026") == date(2026, 12, 30) and st.SituazioneTab._to_date("x") == "x"
    assert st.SituazioneTab._to_date("") is None


def test_the_on_time_delivery_excel_has_the_windows_columns_and_rounding(tmp_path):
    columns = ("cliente", "shipped", "on_time", "late", "on_time_pct", "avg_delay_days")
    labels = {"cliente": "Cliente", "shipped": "Shipped", "on_time": "On Time", "late": "Late",
              "on_time_pct": "On-Time %", "avg_delay_days": "Avg Delay (days, when late)"}
    summary = pd.DataFrame([{"cliente": "MED", "shipped": 6, "on_time": 5, "late": 1, "on_time_pct": 83.33333, "avg_delay_days": 2.42857,
                             "hidden_total": 99}])
    frame = st.on_time_export_frame(summary, columns, labels)
    assert list(frame.columns) == [labels[c] for c in columns]
    st.write_on_time_export(str(tmp_path / "ot.xlsx"), frame)
    sheet = openpyxl.load_workbook(tmp_path / "ot.xlsx")["On-Time Delivery"]
    assert [c.value for c in sheet[2]] == ["MED", 6, 5, 1, 83.3, 2.4]
    assert [sheet.cell(2, c).number_format for c in (5, 6)] == ['0.0"%"', "0.0"]
