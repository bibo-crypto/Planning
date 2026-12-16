"""Runs every check and gathers the findings.

``run_analysis`` is safe to call from a worker thread: it only reads, and a check that raises
is recorded in ``report.failures`` instead of stopping the run.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable

from calculate.analysis import production_store, readers
from calculate.analysis.checks_cross import CROSS_CHECKS
from calculate.analysis.checks_files import GENERIC_CHECKS, PER_SOURCE_CHECKS
from calculate.analysis.checks_insights import production_decisions
from calculate.analysis.checks_program import PROGRAM_CHECKS
from calculate.analysis.checks_state import STATE_CHECKS
from calculate.analysis.findings import AnalysisReport, Finding, Severity
from calculate.analysis.inputs import ProgramState, collect_program_state
from calculate.analysis.settings import AnalysisSettings, make

logger = logging.getLogger(__name__)

Progress = Callable[[str, float], None]


def _call(report: AnalysisReport, name: str, check, *args) -> None:
    report.checks_run.append(name)
    try:
        report.findings.extend(check(*args))
    except Exception as exc:  # noqa: BLE001 -- one broken check must not hide the other findings
        logger.warning("Analysis check %s failed", name, exc_info=True)
        report.failures.append((name, f"{type(exc).__name__}: {exc}"))


def run_analysis(state: ProgramState | None = None, settings: AnalysisSettings | None = None,
                 progress: Progress | None = None) -> AnalysisReport:
    settings = settings or make()
    report = AnalysisReport(started_at=datetime.now())
    notify = progress or (lambda _message, _fraction: None)

    notify("Reading what the program has loaded", 0.02)
    state = state or collect_program_state()
    report.unreadable.update(state.unreadable)

    files = state.existing_files()
    report.source_files = {key: str(path) for key, path in files.items()}
    sources = [key for key in readers.HEADER_HINTS if key in files]
    tables: dict[str, readers.RawTable] = {}
    for position, key in enumerate(sources):
        notify(f"Reading {files[key].name}", 0.05 + 0.6 * position / max(len(sources), 1))
        try:
            tables[key] = readers.read_table(key, files[key])
        except Exception as exc:  # noqa: BLE001 -- an unreadable file is reported, the others are still checked
            logger.warning("Analysis could not read %s", files[key], exc_info=True)
            report.unreadable[key] = f"{files[key].name}: {exc}"

    notify("Checking the files", 0.70)
    for key, table in tables.items():
        for check in GENERIC_CHECKS:
            _call(report, f"{key}.{check.__name__}", check, table, settings)
        for check in PER_SOURCE_CHECKS.get(key, ()):
            _call(report, f"{key}.{check.__name__}", check, table, settings)

    if "produzione" in tables or production_store.has_snapshot():
        notify("Working out machine, month and customer figures", 0.80)

        def production_step():
            # The stored snapshot is used when it is current (also on a computer without the file); else the file.
            report.insights, report.insights_origin = production_store.production_insights(
                tables.get("produzione"), files.get("produzione"), settings)
            return production_decisions(report.insights, settings) if report.insights is not None else []

        _call(report, "produzione.insights", production_step)

    notify("Comparing the files with each other", 0.85)
    for check in CROSS_CHECKS:
        _call(report, check.__name__, check, tables, settings)

    notify("Checking the program's own state", 0.93)
    for check in STATE_CHECKS + PROGRAM_CHECKS:
        _call(report, check.__name__, check, state, settings)

    # "no findings" must never look like "all clean" when part of the run could not happen
    for key, reason in report.unreadable.items():
        report.findings.append(Finding(
            check=f"analysis.unreadable.{key}", area="Analysis", severity=Severity.MEDIUM, source=key,
            title=f"Could not check {key}", detail=reason,
            action="Open the file in Excel to see whether it is damaged, or upload it again.", count=1,
        ))
    for name, reason in report.failures:
        report.findings.append(Finding(
            check=f"analysis.check_failed.{name}", area="Analysis", severity=Severity.MEDIUM,
            title=f"The check '{name}' could not run", detail=reason,
            action="The rest of the analysis is valid; see converter.log for the full error.", count=1,
        ))

    report.finished_at = datetime.now()
    notify("Done", 1.0)
    return report
