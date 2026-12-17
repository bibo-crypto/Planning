"""Put the cells of a PRODUZIONE row back under the header they belong to.

Three kinds of row are found in the report, told apart by their CONTENT (never by row number):

* ``ok``          the cells sit under their headers.
* ``left_shift``  ``Actual time`` is empty and the time cells after it sit one column too far left
                  (``Time Diff.`` holds the actual time, ``Adds #`` the difference, ... ``_col26`` the step count).
* ``extra_cells`` two extra numbers sit in front of ``Codice``, ``Process`` / ``Process type`` are absent, and
                  the start and end are repeated after ``Process type``: customer, colour and times are
                  misaligned (the colour RGB sits under ``Process type``).

A repair is only accepted when the repaired row passes a check the file itself provides:
``Time Diff.`` = ``Actual time`` − ``Theoric Time`` (±2 s).  A row that does not pass is left untouched and
reported as ``unrepairable``.

The same function repairs a DataFrame for the analysis (``repair_frame``) and the rows of the workbook that
``tools/fix_produzione.py`` rewrites, so the page and the fixed file always agree.

Optionally the last column (the day the colour was dyed) is filled from the row's ``End``.  A run that starts and ends on
the same day has an unambiguous day.  A run that crosses midnight could be dated by its Start or its End, so it is only
filled when the file's own rows that already have a date prove the End rule (``DateRule``: at least 30 such rows, 98% of
them dated by their End day); otherwise it is left empty and reported for review.
"""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field

import pandas as pd

from calculate.analysis.readers import datetime_value, duration_seconds, norm

OK = "ok"
LEFT_SHIFT = "left_shift"
EXTRA_CELLS = "extra_cells"
UNREPAIRABLE = "unrepairable"

_RGB = re.compile(r"^RGB\s*\(", re.IGNORECASE)
_DURATION_TEXT = re.compile(r"^-?\d{1,3}:\d{2}(:\d{2})?$")
_REQUIRED = ("codice", "color rgb", "process", "process type", "start", "end", "theoric time", "actual time",
             "time diff.", "adds #", "alarms #", "manual op.s #", "step change #")


@dataclass(frozen=True)
class Layout:
    """Column positions (0-based) of the headers the repair needs."""

    codice: int
    color_rgb: int
    process: int
    process_type: int
    start: int
    end: int
    theoric: int
    actual: int
    diff: int
    adds: int
    alarms: int
    manual: int
    step: int
    names: tuple[str, ...] = ()

    @property
    def date(self) -> int:
        """The unnamed last column: the day the colour was dyed."""
        return self.step + 1

    @property
    def width(self) -> int:
        return self.step + 4            # the shifted rows reach two columns past the date column

    @classmethod
    def from_columns(cls, columns) -> "Layout | None":
        names = [norm(c) for c in columns]
        positions = {}
        for key in _REQUIRED:
            if key not in names:
                return None
            positions[key] = names.index(key)
        return cls(positions["codice"], positions["color rgb"], positions["process"], positions["process type"],
                   positions["start"], positions["end"], positions["theoric time"], positions["actual time"],
                   positions["time diff."], positions["adds #"], positions["alarms #"], positions["manual op.s #"],
                   positions["step change #"], tuple(str(c) for c in columns))

    def name(self, position: int) -> str:
        return (self.names[position] if position < len(self.names) else "") or f"column {position + 1}"


MIN_RULE_EXAMPLES = 30        # rows that already have a date, in the class, before the End rule counts as confirmed
MIN_RULE_AGREEMENT = 0.98     # share of them dated by their End day


@dataclass(frozen=True)
class DateRule:
    """What the file's own dated rows say about which day a run that crosses midnight is dated by.

    ``crossing`` is (rows that cross midnight and already have a date, of which the date is the End day).
    """

    crossing: tuple[int, int] = (0, 0)

    @property
    def crossing_confirmed(self) -> bool:
        total, agree = self.crossing
        return total >= MIN_RULE_EXAMPLES and agree / total >= MIN_RULE_AGREEMENT

    def describe(self) -> str:
        total, agree = self.crossing
        if not total:
            return "no row that crosses midnight has a date yet"
        return f"{agree:,} of {total:,} runs that cross midnight are dated by their End day ({agree / total:.1%})"


def learn_date_rule(rows, layout: "Layout") -> DateRule:
    """The End-day rule as the rows that already have a date show it (see ``DateRule``)."""
    total = agree = 0
    for values in rows:
        padded = list(values) + [None] * (layout.width - len(values))
        stamp = padded[layout.date]
        start, end = datetime_value(padded[layout.start]), datetime_value(padded[layout.end])
        if not isinstance(stamp, _dt.datetime) or start is None or end is None or start.date() == end.date():
            continue
        total += 1
        agree += int(stamp.date() == end.date())
    return DateRule((total, agree))


@dataclass
class RowRepair:
    kind: str
    values: list
    # destination position -> source position the value (and its cell format) came from; None = a new value
    source_of: dict[int, int | None] = field(default_factory=dict)
    dropped: list[tuple[int, object]] = field(default_factory=list)      # (position, old value) not kept anywhere
    date: str = "none"        # kept | filled | number_moved | no_end | review | none
    day_basis: str = ""       # why the dyeing day was written: same day / End day (rule confirmed) / ...
    reason: str = ""


def _empty(value) -> bool:
    if value is None or value is pd.NaT:
        return True
    if isinstance(value, float) and value != value:
        return True
    return isinstance(value, str) and not value.strip()


def _is_rgb(value) -> bool:
    return isinstance(value, str) and bool(_RGB.match(value.strip()))


def _is_duration(value) -> bool:
    if isinstance(value, _dt.datetime):
        return False
    if isinstance(value, (_dt.time, _dt.timedelta)):
        return True
    if isinstance(value, float):
        return value == value and value != int(value) and abs(value) < 100   # a day fraction; 0.0 / 13.0 are counters
    return isinstance(value, str) and bool(_DURATION_TEXT.match(value.strip()))


def _times_agree(theoric, actual, diff) -> bool:
    values = [duration_seconds(v) for v in (theoric, actual, diff)]
    if any(v != v for v in values):
        return False
    return abs((values[1] - values[0]) - values[2]) <= 2


def _classify(old: list, layout: Layout) -> str:
    if _is_rgb(old[layout.process_type]) and not _is_rgb(old[layout.color_rgb]):
        return EXTRA_CELLS
    if (_empty(old[layout.actual]) and _is_duration(old[layout.theoric]) and _is_duration(old[layout.diff])
            and _is_duration(old[layout.adds])):
        return LEFT_SHIFT
    return OK


def _plan(kind: str, layout: Layout) -> tuple[dict[int, int], tuple[int, ...], range]:
    """(destination -> source moves, positions that stay where they are, the positions the repair rewrites)."""
    L = layout
    if kind == EXTRA_CELLS:
        moves = {L.codice + i: L.codice + 2 + i for i in range(5)}                       # Codice .. Color RGB
        moves.update({L.theoric + j: L.theoric + 3 + j for j in range(7)})               # Theoric .. Step
        return moves, (L.start, L.end), range(L.codice, L.width)
    if kind == LEFT_SHIFT:
        return {p: p + 1 for p in range(L.actual, L.step + 1)}, (), range(L.actual, L.step + 2)
    return {}, (), range(0)


def repair_row(values: list, layout: Layout, fill_date: bool = False, date_rule: DateRule | None = None) -> RowRepair:
    old = list(values) + [None] * (layout.width - len(values))
    kind = _classify(old, layout)
    moves, kept, region = _plan(kind, layout)
    new = list(old)
    source_of: dict[int, int | None] = {}
    dropped: list[tuple[int, object]] = []

    if kind != OK:
        for position in region:
            new[position] = None
        for destination, source in moves.items():
            new[destination] = old[source]
            source_of[destination] = source
        for position in kept:
            new[position] = old[position]
            source_of[position] = position
        used = set(moves.values()) | set(kept)
        dropped = [(p, old[p]) for p in region if p not in used and not _empty(old[p])]
        if not _times_agree(new[layout.theoric], new[layout.actual], new[layout.diff]):
            return RowRepair(UNREPAIRABLE, list(values), reason="Time Diff. is not Actual time minus Theoric Time after the move")
        if kind == EXTRA_CELLS and (datetime_value(new[layout.start]) is None or datetime_value(new[layout.end]) is None):
            return RowRepair(UNREPAIRABLE, list(values), reason="Start or End is not a date after the move")

    result = RowRepair(kind, new, source_of, dropped)
    if fill_date:
        _fill_date(result, layout, date_rule or DateRule())
    return result


def _fill_date(result: RowRepair, layout: Layout, rule: DateRule) -> None:
    new, date = result.values, layout.date
    current = new[date]
    if isinstance(current, _dt.datetime):
        result.date = "kept"
        return
    end = datetime_value(new[layout.end])
    if end is None:
        result.date = "no_end"
        return
    start = datetime_value(new[layout.start])
    if start is not None and start.date() == end.date():
        basis = "same day: it started and ended on this day"
    elif rule.crossing_confirmed:
        basis = f"End day: {rule.describe()}"
    else:
        # crosses midnight (or Start is unreadable) and the file does not prove which day it is dated by: a person decides
        result.date = "review"
        result.day_basis = "crosses midnight and the End-day rule is not confirmed by this file: " + rule.describe()
        return
    stamp = _dt.datetime(end.year, end.month, end.day)
    if _empty(current):
        new[date] = stamp
        result.source_of[date] = None
        result.date = "filled"
    elif isinstance(current, (int, float)) and _empty(new[date + 1]):
        new[date + 1] = current                       # a number is sitting in the date cell: keep it next door
        result.source_of[date + 1] = date
        new[date] = stamp
        result.source_of[date] = None
        result.date = "number_moved"
    else:
        result.date = "no_end"                        # something else is there: leave it alone
        return
    result.day_basis = basis


def repair_frame(frame: pd.DataFrame, fill_date: bool = False, date_rule: DateRule | None = None) -> tuple[pd.DataFrame, pd.Series] | None:
    """A repaired copy of a PRODUZIONE table (header names as columns) and the kind of each row.

    None when the table lacks one of the headers the repair needs.
    """
    layout = Layout.from_columns(frame.columns)
    if layout is None:
        return None
    rows = frame.astype(object).values.tolist()
    repaired, kinds = [], []
    for row in rows:
        outcome = repair_row(row, layout, fill_date, date_rule)
        repaired.append(outcome.values[:len(frame.columns)])
        kinds.append(outcome.kind)
    result = pd.DataFrame(repaired, index=frame.index, columns=frame.columns, dtype=object)
    return result, pd.Series(kinds, index=frame.index)
