"""The start-up health marker of an update.

PlanningUpdater.exe starts the new version and waits for this file; a running process alone is not proof that the program works.
It is written once, after the main window has built every page (so a program that crashes while building its pages never writes it).
The path comes from the environment (the updater started Planning itself) or, when the shell started Planning for it (an elevated
updater uses the shell so that Planning runs with normal user rights), from update_health_request.txt in the data folder.
"""
from __future__ import annotations

import os
from pathlib import Path

from utility.utils import APP_DATA_DIR, logger

HEALTH_ENV = "PLANNING_UPDATE_HEALTH_FILE"
HEALTH_REQUEST = APP_DATA_DIR / "update_health_request.txt"


def write_update_health_marker(request_file: Path | None = None) -> Path | None:
    """Write the marker an update is waiting for; returns its path, or None when no update is waiting."""
    request = request_file or HEALTH_REQUEST
    target = os.environ.get(HEALTH_ENV)
    used_request = False
    if not target:
        try:
            target = request.read_text(encoding="utf-8").strip()
            used_request = True
        except OSError:
            return None
    if not target:
        return None
    path = Path(target)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Planning startup completed\n", encoding="utf-8")
        if used_request:
            request.unlink(missing_ok=True)
    except OSError:
        logger.warning("Update health marker %s could not be written", path, exc_info=True)
        return None
    logger.info("Update health marker written: %s", path)
    return path
