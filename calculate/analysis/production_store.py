"""The PRODUZIONE figures kept in SQLite, so the Data Analysis page has production numbers on a computer that does
not have the file.

``refresh_from_file`` runs when a PRODUZIONE file is uploaded: it reads the file the same way the analysis does
(``readers.read_table`` + the layout repair in ``insights.prepare_runs``) and stores ONE row per run with only the
columns the figures need, as the ``produzione_analysis`` snapshot.  ``production_insights`` then builds the figures
from that snapshot when it is current, and from the file otherwise.  The file-quality checks (``checks_files``) never
read this snapshot: they always look at the real file.
"""
from __future__ import annotations

import logging
import os

import pandas as pd

from calculate.analysis import insights, readers
from calculate.analysis.settings import AnalysisSettings
from utility import situazione_db as db

logger = logging.getLogger(__name__)

SNAPSHOT = "produzione_analysis"


def _same_path(a, b) -> bool:
    return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))


def refresh_from_file(path, source_path=None) -> bool:
    """Store the analysis snapshot of the PRODUZIONE file at *path*; never raises.

    *source_path* is the file the person chose when *path* is only a temporary copy of it.  True when a snapshot
    of this file is stored.  When it cannot be built or saved the previous snapshot is removed: a snapshot of an
    older file must never be read as the figures of the new one (the analysis then reads the file instead).
    """
    origin = source_path or path
    try:
        runs = insights.prepare_runs(readers.read_table("produzione", path))
        if runs is None:
            raise ValueError("the table has no Machine Name / Peso column")
        db.save_frame_cache(SNAPSHOT, runs, source_path=origin)
        return True
    except Exception as exc:  # noqa: BLE001 -- the upload itself must not fail because of the analysis copy
        logger.warning("Could not store the production analysis snapshot (%s): %s", os.path.basename(str(origin)), exc,
                       exc_info=True)
        try:
            db.delete_frame_cache(SNAPSHOT)
        except Exception:  # noqa: BLE001
            logger.warning("Could not remove the old production analysis snapshot", exc_info=True)
        return False


def has_snapshot() -> bool:
    try:
        return bool(db.snapshot_meta(SNAPSHOT))
    except Exception:  # noqa: BLE001
        logger.debug("production analysis snapshot status unreadable", exc_info=True)
        return False


def load_runs(current_file=None) -> pd.DataFrame | None:
    """The stored per-run frame, or None when there is none or it is not the data of *current_file*.

    A missing file is fine (the snapshot is what lets another computer work without it).  When the file exists it
    must be the one the snapshot was taken from and unchanged since; otherwise the snapshot is stale.
    """
    try:
        meta = db.snapshot_meta(SNAPSHOT)
        if not meta:
            return None
        if current_file and os.path.isfile(current_file):
            if not meta.get("source_path") or not _same_path(meta["source_path"], current_file):
                return None
            if int(meta.get("source_mtime_ns") or 0) != os.stat(current_file).st_mtime_ns:
                return None
        runs = db.load_frame_cache(SNAPSHOT)
    except Exception:  # noqa: BLE001
        logger.warning("Could not read the production analysis snapshot", exc_info=True)
        return None
    if runs is None or not set(insights.RUN_COLUMNS) <= set(runs.columns):
        return None
    return runs


def production_insights(table: readers.RawTable | None, current_file, settings: AnalysisSettings):
    """``(ProductionInsights or None, origin)``: from the SQLite snapshot when it is current, else from *table*."""
    runs = load_runs(current_file)
    if runs is not None:
        return insights.insights_from_runs(runs, settings), "SQLite snapshot"
    if table is not None:
        return insights.build_production_insights(table, settings), "file"
    return None, ""
