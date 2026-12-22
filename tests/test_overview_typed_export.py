"""The Overview 'typed' Excel export must show what the program shows: no number is guessed from text (1.250 is not 1250,
0070 is not 70) and the decimals of the program are kept."""
import openpyxl
import pandas as pd
import pytest

from gui.tabs import overview_tab as ov


@pytest.mark.parametrize("text, expected", [
    ("12", (12, 0, False)), ("7.5", (7.5, 1, False)), ("1.250", (1.25, 3, False)), ("0.010", (0.01, 3, False)),
    ("1,234", (1234, 0, True)), ("1,234.5", (1234.5, 1, True)), ("3,5", (3.5, 1, False)), ("-4", (-4, 0, False)),
])
def test_numbers_are_read_the_way_the_program_writes_them(text, expected):
    assert ov._strict_number(text) == expected


@pytest.mark.parametrize("text", ["0070", "007", "1.2.3", "M/C 3", "12-3", "", "1,23,4", "--1"])
def test_anything_that_is_not_a_clean_number_stays_text(text):
    assert ov._strict_number(text) is None


def test_a_column_of_codes_is_text_not_numbers():
    assert ov._infer_column_type_from_values(["0070", "0071"]) == "text"
    assert ov._infer_column_type_from_values(["5", "6.5"]) == "number"


def test_the_number_format_keeps_the_decimals_and_the_thousands_separator_of_the_program():
    assert ov._number_format_for(["1.250", "2.5"]) == "0.000"
    assert ov._number_format_for(["3", "4"]) == "0"
    assert ov._number_format_for(["1,234", "5"]) == "#,##0"
    assert ov._number_format_for(["1,234.5", "5"]) == "#,##0.0"


def test_prices_are_exported_with_their_decimals_and_codes_keep_their_zeros(tmp_path, monkeypatch):
    frame = pd.DataFrame({"Codice": ["0070", "0071"], "Prezzo Ord.": ["0.45", "5.50"], "Prezzo Listini": ["0.450", "5.500"],
                          "Rocche": ["12", "30"], "Note": ["x", "y"]})
    target = tmp_path / "out.xlsx"
    monkeypatch.setattr(ov.filedialog, "asksaveasfilename", lambda **k: str(target))
    monkeypatch.setattr(ov.messagebox, "showinfo", lambda *a, **k: None)
    ov.export_dataframe_typed(frame, "x.xlsx")
    ws = openpyxl.load_workbook(target).active
    rows = [[c.value for c in row] for row in ws.iter_rows(min_row=2)]
    assert rows == [["0070", 0.45, 0.45, 12, "x"], ["0071", 5.5, 5.5, 30, "y"]]
    assert [ws.cell(2, c).number_format for c in (2, 3, 4)] == ["0.00", "0.000", "0"]
