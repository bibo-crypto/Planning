from datetime import date, time, timedelta

from openpyxl import Workbook

from parsers.produzione_folder import merge_produzione_folder, merge_produzione_folder_incremental


HEADERS = ["Machine", "Machine Name", "Ordine", "Bagno", "Partia Col", "Rilavorazione", "Peso", "Codice"]


def _workbook(path, sheets):
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets:
        sheet = workbook.create_sheet(title)
        sheet.append(HEADERS)
        for row in rows:
            sheet.append(row)
    workbook.save(path)


def test_merge_produzione_folder_sorts_dates_expands_partita_and_preserves_columns(tmp_path):
    _workbook(tmp_path / "PRODUZIONE 12-2026.xlsx", [("3-12-2026", [[1, "MC", "O", "B", "160018-160153", 0, 131, "C"]])])
    _workbook(tmp_path / "PRODUZIONE 11-2026.xlsx", [("24&25-11-2026", [[1, "MC", "O", "B", 159679, 0, 52, "C"]])])

    output, frame, summary = merge_produzione_folder(tmp_path)

    assert output.name == "PRODUZIONE_MERGED.xlsx"
    assert summary["files"] == 2 and summary["sheets"] == 2 and summary["rows"] == 3
    assert list(frame.columns) == HEADERS + ["Sheet Date"]
    assert list(frame["Partia Col"]) == ["159679", "160018", "160153"]
    assert list(frame["Peso"]) == [52.0, 65.5, 65.5]
    assert list(frame["Sheet Date"]) == [date(2026, 11, 25), date(2026, 12, 3), date(2026, 12, 3)]


def test_merge_splits_additive_production_columns_for_each_partita(tmp_path):
    headers = HEADERS + ["Bagno Pieno", "Bagno ridotto", "Consume acqua", "Theoric Time", "Actual time",
                         "Time Diff.", "Adds #", "Alarms #", "Manual Op.s #"]
    workbook = Workbook()
    workbook.remove(workbook.active)
    sheet = workbook.create_sheet("1-12-2026")
    sheet.append(headers)
    sheet.append([1, "MC", "O", "B", "100-101", 0, 100, "C", 200, 180, 1000,
                  timedelta(hours=2), timedelta(hours=3), timedelta(hours=1), 4, 6, 2])
    workbook.save(tmp_path / "PRODUZIONE.xlsx")

    _output, frame, _summary = merge_produzione_folder(tmp_path)

    assert frame["Peso"].tolist() == [50.0, 50.0]
    assert frame["Consume acqua"].tolist() == [500.0, 500.0]
    assert frame["Bagno Pieno"].tolist() == [100.0, 100.0]
    assert frame["Alarms #"].tolist() == [3.0, 3.0]
    assert frame["Theoric Time"].tolist() == [time(1, 0), time(1, 0)]
    assert frame["Actual time"].tolist() == [time(1, 30)] * 2


def test_incremental_merge_skips_unchanged_files_and_rebuilds_changed_file_only(tmp_path):
    _workbook(tmp_path / "PRODUZIONE 11-2026.xlsx", [("1-11-2026", [[1, "MC", "O1", "B", "100", 0, 10, "C"]])])
    _workbook(tmp_path / "PRODUZIONE 12-2026.xlsx", [("1-12-2026", [[1, "MC", "O2", "B", "200", 0, 20, "C"]])])

    merged_path = tmp_path.parent / "merged.xlsx"
    output, public, internal, _summary, manifest, changed = merge_produzione_folder_incremental(
        tmp_path, None, [], merged_path
    )
    assert changed and len(public) == 2 and output == merged_path

    _output, same_public, same_internal, same_summary, same_manifest, changed = merge_produzione_folder_incremental(
        tmp_path, internal, manifest, merged_path
    )
    assert not changed and same_summary["changed_files"] == 0
    assert same_public.equals(public) and same_manifest == manifest

    _workbook(tmp_path / "PRODUZIONE 12-2026.xlsx", [
        ("1-12-2026", [[1, "MC", "O2", "B", "200", 0, 20, "C"]]),
        ("2-12-2026", [[1, "MC", "O3", "B", "300", 0, 30, "C"]]),
    ])
    _output, updated, _internal, summary, _manifest, changed = merge_produzione_folder_incremental(
        tmp_path, same_internal, same_manifest, merged_path
    )
    assert changed and summary["changed_files"] == 1 and len(updated) == 3
