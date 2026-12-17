"""What a check reports: one ``Finding`` per problem, ``AnalysisReport`` for a whole run."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum


class Severity(IntEnum):
    INFO = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3

    @property
    def label(self) -> str:
        return self.name.title()


class Examples(tuple):
    """The first few evidence lines of a finding, which carries every affected row in ``all_items``.

    A check builds its evidence with ``Examples.of(lines, items)``: the page shows the lines, and "Extract to Excel" writes
    all the items.  Plain tuples still work (``Finding`` then makes one item per line).
    """

    all_items: tuple = ()

    @classmethod
    def of(cls, lines, items=(), limit: int = 5) -> "Examples":
        lines = list(lines)
        shown = cls(lines[:limit])
        shown.all_items = tuple(items) if items else tuple({"Detail": line} for line in lines)
        return shown


@dataclass(frozen=True)
class Finding:
    """One problem found by one check.

    ``check`` is a stable id (``"produzione.shifted_columns"``): the page uses it to
    keep a note about a finding, and tests use it to find a finding.  ``examples`` are
    short lines of evidence (Excel row numbers, Partita codes) so the problem can be
    located in the file; ``count`` is the real number of affected rows, not the length
    of ``examples``.
    """

    check: str
    area: str
    severity: Severity
    title: str
    detail: str
    action: str
    source: str = ""
    count: int = 0
    examples: tuple[str, ...] = ()
    page: str = ""
    # every affected row/item as a dict (the Excel extract); a dict may carry its own "Suggested fix"
    items: tuple[dict, ...] = ()

    def __post_init__(self):
        if not self.items:
            items = getattr(self.examples, "all_items", ()) or tuple({"Detail": line} for line in self.examples)
            object.__setattr__(self, "items", tuple(items))


@dataclass
class AnalysisReport:
    findings: list[Finding] = field(default_factory=list)
    checks_run: list[str] = field(default_factory=list)
    # (check id, message) for a check that raised: the run goes on without it
    failures: list[tuple[str, str]] = field(default_factory=list)
    # sources the run could not read: {source key: reason}
    unreadable: dict[str, str] = field(default_factory=dict)
    started_at: datetime = field(default_factory=datetime.now)
    finished_at: datetime | None = None
    # production figures (calculate.analysis.insights.ProductionInsights) behind the decisions; None when not built
    insights: object | None = None
    # where those figures came from: "SQLite snapshot" (stored at upload) or "file" (the PRODUZIONE workbook was read)
    insights_origin: str = ""
    # source key -> the file that was read (for the Excel extract of a finding)
    source_files: dict[str, str] = field(default_factory=dict)

    def sorted_findings(self) -> list[Finding]:
        return sorted(self.findings, key=lambda f: (-int(f.severity), f.area, f.check))

    def counts(self) -> dict[Severity, int]:
        result = {severity: 0 for severity in Severity}
        for finding in self.findings:
            result[finding.severity] += 1
        return result

    def by_check(self, check: str) -> list[Finding]:
        return [f for f in self.findings if f.check == check]

    def to_frame(self):
        """The findings as a table (for the Excel export): one row per finding, evidence joined with ' | '."""
        import pandas as pd
        return pd.DataFrame([{
            "Severity": f.severity.label, "Area": f.area, "Source": f.source, "Check": f.check,
            "Finding": f.title, "Count": f.count, "What it means": f.detail, "What to do": f.action,
            "Evidence": " | ".join(f.examples), "Page": f.page,
        } for f in self.sorted_findings()])
