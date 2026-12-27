"""Merge the daily sheets from a folder of monthly PRODUZIONE workbooks.

The old Excel macro did this in-place inside one workbook.  Keeping the
operation in Python makes it available from every PRODUZIONE button and lets
the application persist both the original merged columns and its normalized
production snapshot in SQLite.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pandas as pd
from openpyxl import Workbook, load_workbook

from utility.utils import APP_DATA_DIR

REQUIRED_COLUMNS = ("Machine Name", "Partia Col", "Peso", "Codice")
OUTPUT_NAME = "PRODUZIONE_MERGED.xlsx"
INTERNAL_SOURCE_COLUMN = "__source_file"
INTERNAL_SHEET_COLUMN = "__source_sheet"
_DATE_RE = re.compile(r"^\s*(\d{1,2})\s*[-/]\s*(\d{1,2})\s*[-/]\s*(\d{4})\s*$")
_SPLIT_COLUMNS = {
    "peso", "bagno pieno", "bagno ridotto", "consume acqua",
    "theoric time", "actual time", "time diff.",
    "adds #", "alarms #", "manual op.s #",
}


def _sheet_date(name: str) -> date:
    text = str(name).strip()
    match = _DATE_RE.match(text)
    if match:
        day_text, month_text, year_text = match.group(1), match.group(2), match.group(3)
    else:
        # Some old workbooks name a two-day sheet like ``24&25-3-2026``.
        # VBA's CDate would reject that name; using the last day is the least
        # surprising chronological placement for the combined sheet.
        parts = re.findall(r"\d+", text)
        if len(parts) != 4 or len(parts[-1]) != 4:
            raise ValueError(
                f"Sheet {name!r} does not contain a date; expected d-m-yyyy (for example 1-12-2026)."
            )
        day_text, month_text, year_text = parts[1], parts[2], parts[3]
    try:
        return date(int(year_text), int(month_text), int(day_text))
    except ValueError as exc:
        raise ValueError(f"Invalid date in sheet name {name!r}.") from exc


def _number(value) -> float:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(" ", "")
    if not text:
        return 0.0
    # Match the VBA Val(Replace(value, ",", ".")) intent, while also
    # accepting a normal Excel numeric string with a thousands separator.
    if "," in text and "." in text:
        # Both separators: the right-most one is the decimal point, the other groups thousands.
        group = "," if text.rfind(".") > text.rfind(",") else "."
        text = text.replace(group, "")
    text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        match = re.match(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)", text)
        return float(match.group(0)) if match else 0.0


def _is_blank(value) -> bool:
    return value is None or (isinstance(value, float) and pd.isna(value)) or not str(value).strip()


def _duration_seconds(value) -> float | None:
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, time):
        return value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1_000_000
    if isinstance(value, str):
        text = value.strip()
        negative = text.startswith("-")
        parts = text.lstrip("-").split(":")
        if len(parts) in (2, 3) and all(part.isdigit() for part in parts):
            values = [int(part) for part in parts]
            if len(values) == 2:
                seconds = values[0] * 60 + values[1]
            else:
                seconds = values[0] * 3600 + values[1] * 60 + values[2]
            return -seconds if negative else seconds
    return None


def _divide_value(value, count: int):
    """Split additive Excel values without turning duration cells into dates."""
    if count <= 1 or _is_blank(value):
        return value
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value / count
    seconds = _duration_seconds(value)
    if seconds is not None:
        seconds /= count
        if seconds >= 0 and seconds < 24 * 3600:
            whole = int(seconds)
            return time(whole // 3600, (whole % 3600) // 60, whole % 60,
                        int((seconds - whole) * 1_000_000))
        return timedelta(seconds=seconds)
    numeric = _number(value)
    return numeric / count if numeric else value


def _expand_rows(rows: list[list], headers: list[str], sheet_date: date) -> list[list]:
    partia_index = headers.index("Partia Col")
    peso_index = headers.index("Peso")
    output: list[list] = []

    for row in rows:
        values = list(row) + [None] * (len(headers) - len(row))
        if _is_blank(values[partia_index]):
            # The macro removes rows whose column E is empty.
            continue
        raw_partia = values[partia_index]
        if isinstance(raw_partia, float) and raw_partia.is_integer():
            raw_partia = int(raw_partia)          # a number cell must not become "159679.0"
        partia = str(raw_partia).strip()
        pieces = [piece.strip() for piece in partia.split("-")]
        pieces = [piece for piece in pieces if piece]
        if not pieces:
            continue
        base = pieces[0]
        weight = _number(values[peso_index])
        share = weight / len(pieces)
        for piece_index, piece in enumerate(pieces):
            expanded = values.copy()
            if piece_index == 0:
                full_number = base
            elif len(piece) < len(base):
                full_number = base[: len(base) - len(piece)] + piece
            else:
                full_number = piece
            expanded[partia_index] = full_number
            for column_index, header in enumerate(headers):
                if " ".join(str(header).split()).casefold() in _SPLIT_COLUMNS:
                    expanded[column_index] = _divide_value(values[column_index], len(pieces))
            # Peso is part of the explicit split set, but keep the VBA
            # compatible numeric result for numeric/text decimal cells.
            expanded[peso_index] = share
            expanded.append(sheet_date)
            output.append(expanded)
    return output


_TAG = "\x1f"


def _encode_cell(value):
    """A date/time/duration cell as tagged text, so the JSON snapshot can give the same type back."""
    if value is pd.NaT:
        return None
    if isinstance(value, datetime):
        return f"{_TAG}dt:{value.isoformat()}"
    if isinstance(value, date):
        return f"{_TAG}d:{value.isoformat()}"
    if isinstance(value, time):
        return f"{_TAG}t:{value.isoformat()}"
    if isinstance(value, timedelta):
        return f"{_TAG}td:{value.total_seconds()}"
    return value


def _decode_cell(value):
    if not isinstance(value, str) or not value.startswith(_TAG):
        return value
    kind, _, text = value[1:].partition(":")
    if kind == "dt":
        return datetime.fromisoformat(text)
    if kind == "d":
        return date.fromisoformat(text)
    if kind == "t":
        return time.fromisoformat(text)
    if kind == "td":
        return timedelta(seconds=float(text))
    return value


def _map_object_columns(frame: pd.DataFrame, convert) -> pd.DataFrame:
    out = frame.copy()
    for column in out.columns:
        # duration columns (timedelta64) are not restored by the snapshot either
        if out[column].dtype == object or out[column].dtype.kind == "m":
            out[column] = pd.Series([convert(v) for v in out[column]], index=out.index, dtype=object)
    return out


def encode_cached_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """Prepare the internal rows for the SQLite snapshot (see :func:`decode_cached_rows`)."""
    return _map_object_columns(frame, _encode_cell)


def decode_cached_rows(frame: pd.DataFrame | None) -> pd.DataFrame | None:
    """Undo :func:`encode_cached_rows` after loading the snapshot."""
    return None if frame is None else _map_object_columns(frame, _decode_cell)


def _workbooks(folder: Path) -> list[Path]:
    files = sorted(
        (path for path in folder.iterdir()
         # "~$name.xlsx" is the lock file Excel keeps beside an open workbook; it is not a workbook.
         if path.is_file() and path.suffix.lower() in {".xlsx", ".xlsm"} and not path.name.startswith("~$")),
        key=lambda path: (path.name.casefold(), path.name),
    )
    if not files:
        raise ValueError("No .xlsx or .xlsm PRODUZIONE workbooks were found in the selected folder.")
    return files


def merge_produzione_folder(folder: str | Path, output_path: str | Path | None = None) -> tuple[Path, pd.DataFrame, dict]:
    """Merge every dated sheet in *folder* and return ``(output, raw_frame, summary)``.

    Rows are globally ordered by the date encoded in the sheet name, then by
    workbook and sheet order.  ``raw_frame`` keeps the workbook's original
    column order and appends ``Sheet Date`` as the macro did.
    """
    folder_path = Path(folder).expanduser().resolve()
    if not folder_path.is_dir():
        raise ValueError(f"Selected PRODUZIONE folder does not exist: {folder_path}")

    records: list[tuple[date, str, int, list[str], list[list]]] = []
    headers: list[str] | None = None
    files = _workbooks(folder_path)
    for file_index, path in enumerate(files):
        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"Could not read {path.name}: {exc}") from exc
        try:
            for sheet_index, sheet in enumerate(workbook.worksheets):
                if sheet.title == "Merged Data":
                    continue
                sheet_day = _sheet_date(sheet.title)
                iterator = sheet.iter_rows(values_only=True)
                try:
                    header_row = list(next(iterator))
                except StopIteration:
                    continue
                current_headers = [str(value).strip() if value is not None else "" for value in header_row]
                while current_headers and not current_headers[-1]:
                    current_headers.pop()
                if headers is None:
                    headers = current_headers
                    missing = [name for name in REQUIRED_COLUMNS if name not in headers]
                    if missing:
                        raise ValueError(f"{path.name}/{sheet.title} is missing columns: {', '.join(missing)}")
                elif current_headers != headers:
                    raise ValueError(
                        f"Column order in {path.name}/{sheet.title} differs from the first PRODUZIONE sheet."
                    )
                rows = []
                for row in iterator:
                    values = list(row[: len(headers)])
                    if any(not _is_blank(value) for value in values):
                        rows.append(values)
                records.append((sheet_day, path.name.casefold(), sheet_index, headers, rows))
        finally:
            workbook.close()

    if headers is None or not records:
        raise ValueError("No dated, non-empty sheets were found in the selected PRODUZIONE folder.")

    records.sort(key=lambda item: (item[0], item[1], item[2]))
    merged_rows: list[list] = []
    for sheet_day, _file_name, _sheet_index, sheet_headers, rows in records:
        merged_rows.extend(_expand_rows(rows, sheet_headers, sheet_day))

    output_headers = list(headers) + ["Sheet Date"]
    frame = pd.DataFrame(merged_rows, columns=output_headers)
    if frame.empty:
        raise ValueError("The selected PRODUZIONE folder contains no usable rows.")

    destination = Path(output_path) if output_path else Path(APP_DATA_DIR) / "cache" / OUTPUT_NAME
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = destination.with_name(destination.name + ".tmp")
    try:
        workbook = Workbook(write_only=True)
        sheet = workbook.create_sheet("Merged Data")
        sheet.append(output_headers)
        for row in frame.itertuples(index=False, name=None):
            sheet.append([None if _is_blank(value) else value for value in row])
        workbook.save(temp_path)
        temp_path.replace(destination)
    finally:
        temp_path.unlink(missing_ok=True)     # left over only when saving or replacing failed

    summary = {
        "files": len(files),
        "sheets": len(records),
        "rows": len(frame),
        "first_date": records[0][0],
        "last_date": records[-1][0],
    }
    return destination, frame, summary


def produzione_folder_manifest(folder: str | Path) -> list[dict]:
    """Return a cheap manifest used to skip unchanged PRODUZIONE workbooks."""
    folder_path = Path(folder).expanduser().resolve()
    return [
        {"name": path.name, "size": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns}
        for path in _workbooks(folder_path)
    ]


def _read_produzione_workbook(path: Path, expected_headers: list[str] | None = None):
    """Read one workbook and retain file/sheet provenance for incremental updates."""
    workbook = load_workbook(path, read_only=True, data_only=True)
    records = []
    headers = expected_headers
    try:
        for sheet in workbook.worksheets:
            if sheet.title == "Merged Data":
                continue
            sheet_day = _sheet_date(sheet.title)
            iterator = sheet.iter_rows(values_only=True)
            try:
                header_row = list(next(iterator))
            except StopIteration:
                continue
            current_headers = [str(value).strip() if value is not None else "" for value in header_row]
            while current_headers and not current_headers[-1]:
                current_headers.pop()
            if headers is None:
                headers = current_headers
                missing = [name for name in REQUIRED_COLUMNS if name not in headers]
                if missing:
                    raise ValueError(f"{path.name}/{sheet.title} is missing columns: {', '.join(missing)}")
            elif current_headers != headers:
                raise ValueError(
                    f"Column order in {path.name}/{sheet.title} differs from the first PRODUZIONE sheet."
                )
            rows = []
            for row in iterator:
                values = list(row[: len(headers)])
                if any(not _is_blank(value) for value in values):
                    rows.append(values)
            for row in _expand_rows(rows, headers, sheet_day):
                row.extend([path.name, sheet.title])
                records.append(row)
    finally:
        workbook.close()
    return headers, records


def _write_merged_workbook(destination: Path, frame: pd.DataFrame, headers: list[str]) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = destination.with_name(destination.name + ".tmp")
    try:
        workbook = Workbook(write_only=True)
        sheet = workbook.create_sheet("Merged Data")
        sheet.append(headers)
        for row in frame.itertuples(index=False, name=None):
            sheet.append([None if _is_blank(value) else value for value in row])
        workbook.save(temp_path)
        temp_path.replace(destination)
    finally:
        temp_path.unlink(missing_ok=True)     # left over only when saving or replacing failed


def merge_produzione_folder_incremental(
    folder: str | Path,
    cached_rows: pd.DataFrame | None,
    previous_manifest: list[dict] | None,
    output_path: str | Path | None = None,
) -> tuple[Path, pd.DataFrame, pd.DataFrame, dict, list[dict], bool]:
    """Merge only new/changed PRODUZIONE workbooks.

    Returns ``(output, public_frame, internal_rows, summary, manifest, changed)``.
    ``internal_rows`` keeps source provenance and is intended only for SQLite;
    ``public_frame`` preserves the original production columns and ``Sheet Date``.
    """
    folder_path = Path(folder).expanduser().resolve()
    files = _workbooks(folder_path)
    manifest = [
        {"name": path.name, "size": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns}
        for path in files
    ]
    old_manifest = {item.get("name"): item for item in (previous_manifest or []) if item.get("name")}
    new_manifest = {item["name"]: item for item in manifest}
    cache_ok = (
        cached_rows is not None
        and not cached_rows.empty
        and INTERNAL_SOURCE_COLUMN in cached_rows.columns
        and INTERNAL_SHEET_COLUMN in cached_rows.columns
    )
    unchanged = cache_ok and old_manifest == new_manifest

    if unchanged:
        internal = cached_rows.copy()
        public_headers = [column for column in internal.columns
                          if column not in {INTERNAL_SOURCE_COLUMN, INTERNAL_SHEET_COLUMN}]
        public = internal[public_headers].copy()
        destination = Path(output_path) if output_path else Path(APP_DATA_DIR) / "cache" / OUTPUT_NAME
        return destination, public, internal, {
            "files": len(files), "sheets": int(internal[INTERNAL_SHEET_COLUMN].nunique()),
            "rows": len(public), "changed_files": 0,
        }, manifest, False

    headers = None
    unchanged_names = {
        name for name, item in new_manifest.items()
        if old_manifest.get(name) == item
    }
    # The cached column layout only matters when cached rows are reused.  When every workbook changed
    # (for example the export gained a column) the new files define the layout.
    if cache_ok and unchanged_names:
        cached_headers = [column for column in cached_rows.columns
                          if column not in {INTERNAL_SOURCE_COLUMN, INTERNAL_SHEET_COLUMN}]
        headers = [str(column) for column in cached_headers if str(column) != "Sheet Date"]
    chunks = []
    if cache_ok and unchanged_names:
        chunks.append(cached_rows[cached_rows[INTERNAL_SOURCE_COLUMN].isin(unchanged_names)].copy())

    changed_files = 0
    for path in files:
        if path.name in unchanged_names:
            continue
        file_headers, rows = _read_produzione_workbook(path, headers)
        headers = file_headers
        changed_files += 1
        if rows:
            chunks.append(pd.DataFrame(
                rows, columns=headers + ["Sheet Date", INTERNAL_SOURCE_COLUMN, INTERNAL_SHEET_COLUMN]
            ))

    if headers is None or not chunks:
        raise ValueError("No dated, non-empty sheets were found in the selected PRODUZIONE folder.")
    internal = pd.concat(chunks, ignore_index=True)
    internal["Sheet Date"] = pd.to_datetime(internal["Sheet Date"], errors="coerce").dt.date
    internal = internal.sort_values(
        ["Sheet Date", INTERNAL_SOURCE_COLUMN, INTERNAL_SHEET_COLUMN], kind="stable"
    ).reset_index(drop=True)
    public_headers = headers + ["Sheet Date"]
    public = internal[public_headers].copy()
    destination = Path(output_path) if output_path else Path(APP_DATA_DIR) / "cache" / OUTPUT_NAME
    _write_merged_workbook(destination, public, public_headers)
    summary = {
        "files": len(files), "sheets": int(internal[INTERNAL_SHEET_COLUMN].nunique()),
        "rows": len(public), "changed_files": changed_files,
    }
    return destination, public, internal, summary, manifest, True
