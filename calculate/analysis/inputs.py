"""What the program itself knows, gathered once per run (read-only).

``collect_program_state`` reads the upload log, the stored source paths, the Situazione rows
and the notifications.  Every read is isolated: if one fails the run goes on with what it has.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from utility import notifications, orders_db, situazione_db as db, source_hub

logger = logging.getLogger(__name__)


@dataclass
class ProgramState:
    # source key -> stored file path ('' when never uploaded)
    paths: dict[str, str] = field(default_factory=dict)
    ready: dict[str, bool] = field(default_factory=dict)
    # source key -> last upload record from upload_log
    uploads: dict[str, dict] = field(default_factory=dict)
    states: pd.DataFrame | None = None            # partita_state rows (Situazione)
    uscita: pd.DataFrame | None = None            # normalized Uscita snapshot (partita, data_uscita)
    # the normalized snapshots Situazione is computed from (wincoint, dfm, data_prod, copertura, uscita, qualita)
    frames: dict[str, pd.DataFrame] = field(default_factory=dict)
    codes_map: dict | None = None                 # Articolo -> Titolo, as Situazione uses it
    orders: pd.DataFrame | None = None            # open orders (the Create Orders / Shared Orders list)
    notifications: list[dict] = field(default_factory=list)
    unreadable: dict[str, str] = field(default_factory=dict)

    def existing_files(self) -> dict[str, Path]:
        return {k: Path(p) for k, p in self.paths.items() if p and os.path.isfile(p)}


def collect_program_state() -> ProgramState:
    state = ProgramState()
    for key in source_hub.SOURCES:
        try:
            state.paths[key] = source_hub.stored_path(key)
            state.ready[key] = bool(source_hub.is_ready(key))
            state.uploads[key] = source_hub.upload_info(key)
        except Exception as exc:  # noqa: BLE001 -- one source must not stop the run
            logger.warning("Analysis could not read the status of source %s", key, exc_info=True)
            state.unreadable[key] = f"status unreadable: {exc}"
    try:
        rows = db.get_all_states()
        state.states = pd.DataFrame(list(rows.values())) if rows else pd.DataFrame()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Analysis could not read Situazione rows", exc_info=True)
        state.unreadable["situazione"] = f"Situazione rows unreadable: {exc}"
    try:
        from utility import source_manager
        for name in SITUAZIONE_SOURCES:
            frame = source_manager.load(name)
            if frame is not None:
                state.frames[name] = frame
        state.uscita = state.frames.get("uscita")
        state.codes_map = db.load_codes()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Analysis could not read the stored source snapshots", exc_info=True)
        state.unreadable["snapshots"] = f"stored source snapshots unreadable: {exc}"
    try:
        state.orders = _open_orders()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Analysis could not read the open orders", exc_info=True)
        state.unreadable["orders"] = f"open orders unreadable: {exc}"
    try:
        state.notifications = notifications.list_all()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Analysis could not read the notifications", exc_info=True)
        state.unreadable["notifications"] = f"notifications unreadable: {exc}"
    return state


SITUAZIONE_SOURCES = ("wincoint", "dfm", "data_prod", "copertura", "uscita", "qualita")


def _open_orders() -> pd.DataFrame | None:
    """The open orders with the fields of each order (Partita Col, Cliente, Consegna, ...) as columns."""
    import json
    rows = []
    for record in orders_db.list_open(orders_db.DB_PATH):      # read at call time: a test points DB_PATH elsewhere
        try:
            fields = json.loads(record.get("order_json") or "{}")
        except ValueError:
            fields = {}
        rows.append({**fields, "_created_at": record.get("created_at"), "_updated_at": record.get("updated_at"),
                     "_source_file": record.get("source_file"), "_sheet": record.get("sheet_name")})
    return pd.DataFrame(rows) if rows else None


def parse_stamp(text) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
