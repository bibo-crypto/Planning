"""Read a source workbook as it really is, for the quality checks.

The program's loaders (parsers/situazione_loaders.py) clean a file while they read it
(drop repeated headers, drop rows they do not use), so they cannot tell what was wrong in
the file.  These readers keep every row.  The header row is found by its CONTENT (the row
that holds most of a source's known header names), so an extra title line or a moved
column does not break the check, and nothing is read by position.
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

# source key -> header names (normalised) that identify the table of that source
HEADER_HINTS: dict[str, tuple[str, ...]] = {
    "produzione": ("partia col", "machine name", "peso", "codice", "start", "end", "rilavorazione",
                   "color rgb", "process type"),
    "dfm": ("partitadfm", "articolodfm", "descrizionecdmacchina", "disposizionedfm", "datains",
            "data_uscita", "data_cliente"),
    "listini": ("listinolpz", "articololpz", "livellolpz", "prezzolpz", "clcolore"),
    "magazino": ("magazzino", "articolo", "partita", "esistenza", "saldo"),
    "lotti": ("articolo", "partita", "qesi", "lotto", "cldescr"),
    "articoli": ("articolo filato", "marca", "titolo"),
    "uscita": ("partita", "data mandato", "quantita'", "tipo cs", "causale", "contro magazzino"),
    "qualita": ("partita", "data mandato", "quantita'", "tipo cs", "causale"),
    "wincoint": ("cliente", "articolo", "partita", "ordinata", "consegna", "data", "rimanenza"),
    "copertura": ("n. bagno", "machine", "batch start", "redye"),
}

HEADER_SEARCH_ROWS = 20


def norm(value) -> str:
    """Header text as it is compared: no extra spaces, no case."""
    return " ".join(str(value).split()).casefold()


@dataclass
class RawTable:
    """A source file as a table of cells.

    The index of ``frame`` is the 0-based row number in the sheet, so ``excel_row(i)`` is
    the row a person sees in Excel.  ``columns`` are the header texts (blank headers get
    ``_colN``); ``repeated_headers`` are the sheet rows that repeat the header inside the data.
    """

    key: str
    path: Path
    sheet: str
    header_row: int
    frame: pd.DataFrame
    repeated_headers: list[int] = field(default_factory=list)
    top_cells: list[str] = field(default_factory=list)   # text of the cells above the header (title, print date)

    def column(self, *names: str) -> str | None:
        """The real column whose header is one of *names* (compared by normalised text)."""
        wanted = {norm(n) for n in names}
        return next((c for c in self.frame.columns if norm(c) in wanted), None)

    def series(self, *names: str) -> pd.Series | None:
        name = self.column(*names)
        return self.frame[name] if name is not None else None

    @staticmethod
    def excel_row(index) -> int:
        return int(index) + 1


def _unique_columns(headers: list) -> list[str]:
    seen: dict[str, int] = {}
    columns = []
    for position, header in enumerate(headers):
        text = "" if pd.isna(header) else " ".join(str(header).split())
        if not text or text.lower() == "nan":
            text = f"_col{position}"
        count = seen.get(text, 0)
        seen[text] = count + 1
        columns.append(text if count == 0 else f"{text}#{count + 1}")
    return columns


def _find_header(raw: pd.DataFrame, hints: tuple[str, ...]) -> tuple[int, int]:
    """(row index, hits) of the first row holding the most known header names."""
    wanted = set(hints)
    best_row, best_hits = -1, 0
    for r in range(min(HEADER_SEARCH_ROWS, len(raw))):
        hits = len({norm(v) for v in raw.iloc[r].tolist() if not pd.isna(v)} & wanted)
        if hits > best_hits:
            best_row, best_hits = r, hits
    return best_row, best_hits


def _needed_hits(hints: tuple[str, ...]) -> int:
    return max(2, int(len(hints) * 0.6 + 0.999))


def read_table(key: str, path: str | os.PathLike) -> RawTable:
    """Read *path* as source *key*; raises ValueError when no header row is recognised.

    Nothing is kept between runs: the tables of ten workbooks are large, and a run is started by the person.
    """
    hints = HEADER_HINTS[key]
    path = Path(path)
    # Closed here: an open handle makes Windows refuse to replace the file (PRODUZIONE_MERGED.xlsx).
    with pd.ExcelFile(path) as workbook:
        chosen = None
        for sheet in workbook.sheet_names:
            raw = workbook.parse(sheet, header=None)
            row, hits = _find_header(raw, hints)
            if row >= 0 and hits >= _needed_hits(hints):
                chosen = (sheet, raw, row)
                break
    if chosen is None:
        raise ValueError(f"no header row of the {key} table was found in {path.name}")
    sheet, raw, header_row = chosen

    columns = _unique_columns(raw.iloc[header_row].tolist())
    body = raw.iloc[header_row + 1:].copy()
    body.columns = columns
    body = body.dropna(how="all")

    # a header repeated inside the data: a row where at least half of the named columns hold their own header text
    repeated: list[int] = []
    named = [c for c in columns if not c.startswith("_col")]
    if len(body) and named:
        equal = pd.concat([body[c].map(norm) == norm(c) for c in named], axis=1).sum(axis=1)
        repeated = [int(i) for i in body.index[equal >= max(2, len(named) // 2)]]
        body = body.drop(index=repeated)

    top = [str(v).strip() for r in range(header_row) for v in raw.iloc[r].tolist()
           if not pd.isna(v) and str(v).strip()]
    return RawTable(key, path, str(sheet), header_row, body, repeated, top)


# ---------------------------------------------------------------------------
# Cell parsing (the files hold text and real Excel values side by side)
# ---------------------------------------------------------------------------
_DATE_FORMATS = (
    "%d.%m.%y %I:%M:%S %p", "%d.%m.%y %H:%M:%S", "%d.%m.%Y %H:%M:%S",
    "%d.%m.%y", "%d.%m.%Y", "%d/%m/%Y", "%d/%m/%y", "%d/%m/%Y %H:%M:%S",
)


def to_text(series: pd.Series) -> pd.Series:
    """Cells as trimmed text; blank cells become ''."""
    return series.where(series.notna(), "").astype(str).str.strip().replace({"nan": "", "NaT": ""})


def to_dates(series: pd.Series) -> pd.Series:
    """Date cells (Excel dates or text such as ``23.04.25 06:09:07 PM`` / ``30/10/2204``) as timestamps.

    Years far outside the range pandas can hold (``30/10/2204`` is fine, year 9999 is not)
    become NaT; callers that look for implausible dates read the year from ``to_text``.
    """
    result = pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns]")
    already = series.map(lambda v: isinstance(v, (pd.Timestamp,)) or hasattr(v, "year") and not isinstance(v, str))
    if already.any():
        result[already] = pd.to_datetime(series[already], errors="coerce")
    text = to_text(series).str.replace(r"\s+", " ", regex=True)
    for fmt in _DATE_FORMATS:
        todo = result.isna() & ~already & (text != "")
        if not todo.any():
            break
        result[todo] = pd.to_datetime(text[todo], format=fmt, errors="coerce")
    return result


def to_numbers(series: pd.Series) -> pd.Series:
    """Numbers from numeric cells or text with a decimal comma / thousands dots (``1.234,5``)."""
    numeric = pd.to_numeric(series, errors="coerce")
    text = to_text(series)
    todo = numeric.isna() & (text != "")
    if todo.any():
        cleaned = text[todo].str.replace(" ", "", regex=False)
        both = cleaned.str.contains(",", regex=False) & cleaned.str.contains(".", regex=False)
        cleaned = cleaned.where(~both, cleaned.str.replace(".", "", regex=False))
        cleaned = cleaned.str.replace(",", ".", regex=False)
        numeric[todo] = pd.to_numeric(cleaned, errors="coerce")
    return numeric


_YEAR_AT_END = re.compile(r"(\d{4})\s*(?:\d{1,2}:\d{2}.*)?$")


def year_of_text(value: str) -> int | None:
    """The 4-digit year at the end of a ``dd/mm/yyyy`` text, whatever pandas can represent."""
    match = _YEAR_AT_END.search(str(value).strip())
    return int(match.group(1)) if match else None


def duration_seconds(value) -> float:
    """One duration cell in seconds: a time cell, a timedelta or text such as ``-2:26:26`` (the report writes a
    positive time as a time cell and a negative one as text).  NaN for anything else."""
    if isinstance(value, _dt.datetime):
        return float("nan")                           # a date-time is not a duration
    if isinstance(value, _dt.time):
        return value.hour * 3600 + value.minute * 60 + value.second
    if isinstance(value, _dt.timedelta):
        return value.total_seconds()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # a time stored as a plain number is a fraction of a day (0.518056 = 12:26:00)
        return float(value) * 86400 if value == value and abs(value) < 100 else float("nan")
    if isinstance(value, str):
        text = value.strip()
        negative = text.startswith("-")
        try:
            parts = [int(p) for p in text.lstrip("-").split(":")]
        except ValueError:
            return float("nan")
        if not 1 <= len(parts) <= 3:
            return float("nan")
        parts += [0] * (3 - len(parts))
        seconds = parts[0] * 3600 + parts[1] * 60 + parts[2]
        return -seconds if negative else seconds
    return float("nan")


def to_seconds(series: pd.Series) -> pd.Series:
    """Durations in seconds for a column of duration cells (see ``duration_seconds``)."""
    return series.map(duration_seconds).astype("float64")


def datetime_value(value) -> _dt.datetime | None:
    """One date/time cell (an Excel date or text such as ``23.04.25   06:31:26 am``) as a datetime; None when unreadable."""
    if isinstance(value, _dt.datetime):
        return value
    if isinstance(value, str):
        text = " ".join(value.split())
        for fmt in _DATE_FORMATS:
            try:
                return _dt.datetime.strptime(text, fmt)
            except ValueError:
                continue
    return None
