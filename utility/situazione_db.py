"""
db.py
SQLite persistence layer for the Dyeing Situation Tracker.

Tables:
- partita_state : one row per Partita (batch). Holds the current computed
  situation plus the rolling old_comment / new_comment history that used to
  live in the Old Situazione -> WOORKSHEET -> New Situazione Excel chain.
- codes         : Articoli reference table (Articolo Filato -> Titolo).
  Uploaded rarely; persists until the user re-uploads it.
- upload_log    : last validated upload per source, so the app can show
  green/red status per source tab and know what "no changes" means.
"""
import sqlite3
import json
import time
import hashlib
import os
from io import StringIO
from datetime import datetime
from utility.sqlite_retry import connect_with_retry

from utility.utils import APP_DATA_DIR, logger

DB_DIR = APP_DATA_DIR / "situazione"
DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = str(DB_DIR / "dyeing_tracker.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS partita_state (
    partita         TEXT PRIMARY KEY,
    cliente         TEXT,
    articolo        TEXT,
    titolo          TEXT,
    codice          TEXT,
    colore          TEXT,
    ordine          TEXT,
    riga            TEXT,
    data            TEXT,
    consegna        TEXT,
    rocche          TEXT,
    mc              TEXT,
    comment         TEXT,
    cq              TEXT,
    bagno           TEXT,
    tinto           TEXT,
    planedate       TEXT,
    data_qualita    TEXT,
    data_uscita     TEXT,
    custom          TEXT,
    days_in_qc      TEXT,
    ritardo_consegna TEXT,
    old_comment     TEXT,
    new_comment     TEXT,
    prezzo          TEXT,
    last_seen_at    TEXT,
    row_hash        TEXT
);

CREATE TABLE IF NOT EXISTS codes (
    articolo_filato TEXT PRIMARY KEY,
    titolo          TEXT
);

-- partita is already indexed (it's the primary key). The rest are
-- columns the app actually filters/searches/sorts by (Situazione
-- Generale's own search box, and the delivery/exit-date-driven Overview
-- cards) -- on a large history these were full table scans without an
-- index.
CREATE INDEX IF NOT EXISTS idx_partita_state_articolo ON partita_state(articolo);
CREATE INDEX IF NOT EXISTS idx_partita_state_bagno ON partita_state(bagno);
CREATE INDEX IF NOT EXISTS idx_partita_state_cliente ON partita_state(cliente);
CREATE INDEX IF NOT EXISTS idx_partita_state_data_uscita ON partita_state(data_uscita);
CREATE INDEX IF NOT EXISTS idx_partita_state_consegna ON partita_state(consegna);

CREATE TABLE IF NOT EXISTS upload_log (
    source_name     TEXT PRIMARY KEY,
    file_name       TEXT,
    file_path       TEXT,
    uploaded_at     TEXT,
    row_count       INTEGER,
    status          TEXT,
    message         TEXT,
    data_json       TEXT
);
CREATE TABLE IF NOT EXISTS frame_cache (
    source_name TEXT PRIMARY KEY,
    data_json TEXT NOT NULL,
    saved_at TEXT NOT NULL
);
-- Versioned row-level snapshots.  frame_cache remains as a backward-
-- compatible fallback for old installations, while new writes use these
-- tables so metadata and rows can be invalidated/queryed independently.
CREATE TABLE IF NOT EXISTS source_snapshot (
    source_name TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL DEFAULT 1,
    source_path TEXT,
    source_mtime_ns INTEGER,
    row_count INTEGER NOT NULL DEFAULT 0,
    saved_at TEXT NOT NULL,
    data_fingerprint TEXT,
    column_meta TEXT,
    payload_json TEXT
);
CREATE TABLE IF NOT EXISTS source_snapshot_row (
    source_name TEXT NOT NULL,
    row_number INTEGER NOT NULL,
    row_json TEXT NOT NULL,
    PRIMARY KEY (source_name, row_number),
    FOREIGN KEY (source_name) REFERENCES source_snapshot(source_name) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_source_snapshot_row_source ON source_snapshot_row(source_name);
"""


# Columns introduced after the first schema, each added in place by init_db() (type is TEXT for all of them).
_LATER_COLUMNS = (
    ("source_snapshot", "data_fingerprint"),
    ("source_snapshot", "column_meta"),
    ("source_snapshot", "payload_json"),
    ("partita_state", "custom"),
    ("partita_state", "ritardo_consegna"),
    ("upload_log", "file_path"),
    ("partita_state", "prezzo"),
)


def _add_column_if_missing(conn, table, column):
    """ALTER TABLE ... ADD COLUMN, but only when the column is really missing.

    The old code ignored every sqlite3.OperationalError here, so a read-only database, an I/O failure or a
    lock skipped the upgrade silently and the program failed later with "no such column".  Now the column
    list is read first; the only error still ignored is "duplicate column name" (another process added it
    between our check and our ALTER).  Anything else propagates with the original traceback.
    """
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column in existing:
        return
    try:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
        conn.commit()
        logger.info("Database upgrade: added %s.%s", table, column)
    except sqlite3.OperationalError as exc:
        if "duplicate column name" not in str(exc).lower():
            raise


def get_conn():
    return connect_with_retry(
        DB_PATH,
        timeout=5,
        row_factory=sqlite3.Row,
        pragmas=("PRAGMA busy_timeout=5000", "PRAGMA synchronous=NORMAL", "PRAGMA foreign_keys=ON"),
    )


# SQLite errors that can clear up by themselves a moment later (antivirus / cloud-sync / another process
# touching the -wal/-shm files).  The user's own log shows "disk I/O error" at a start that worked on the
# next try.  Anything else (read-only, corrupt, a real failure) is never retried.
_TRANSIENT_ERRORS = ("database is locked", "disk i/o error")
_INIT_ATTEMPTS = 3


def init_db():
    """Create / upgrade the schema; a transient lock or I/O error is retried a few times, then raised."""
    for attempt in range(1, _INIT_ATTEMPTS + 1):
        try:
            _init_db_once()
            return
        except sqlite3.OperationalError as exc:
            transient = any(marker in str(exc).lower() for marker in _TRANSIENT_ERRORS)
            if not transient or attempt == _INIT_ATTEMPTS:
                raise
            logger.warning("Database init attempt %d/%d failed (%s); retrying", attempt, _INIT_ATTEMPTS, exc)
            time.sleep(0.5 * attempt)


def _init_db_once():
    """Create the SQLite schema and apply the small in-place migrations.

    Switches the database to WAL mode, runs the schema script, then adds the columns
    introduced later (fingerprint, column metadata, payload, custom, ...).  A column is only added when
    it is missing, so this is safe on every start; a real failure (read-only, I/O, locked) is raised.
    """
    conn = get_conn()
    try:
        # WAL is persistent database configuration; set once at initialization,
        # not on each short-lived read connection (which can add lock/IO overhead).
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        conn.commit()
        # Columns added after the first release.  Prezzo Ord. (partita_state.prezzo) is the price actually
        # entered in Wincoint (see situazione_loaders.load_wincoint_orders); rows saved before it existed
        # read back with an empty prezzo until their next Refresh.
        for table, column in _LATER_COLUMNS:
            _add_column_if_missing(conn, table, column)
    finally:
        conn.close()


def save_upload(source_name, file_name, row_count, status, message, data_json=None, file_path=None):
    """Record the last upload of a source (file, row count, status, message) in upload_log; one row per source, replaced on every upload."""
    conn = get_conn()
    try:
        conn.execute(
            """INSERT INTO upload_log (source_name, file_name, file_path, uploaded_at, row_count, status, message, data_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(source_name) DO UPDATE SET
                 file_name=excluded.file_name,
                 file_path=excluded.file_path,
                 uploaded_at=excluded.uploaded_at,
                 row_count=excluded.row_count,
                 status=excluded.status,
                 message=excluded.message,
                 data_json=excluded.data_json""",
            (source_name, file_name, file_path, datetime.now().isoformat(timespec="seconds"),
             row_count, status, message, data_json),
        )
        conn.commit()
    finally:
        conn.close()


def get_upload(source_name):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM upload_log WHERE source_name=?", (source_name,)).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def get_all_uploads():
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM upload_log").fetchall()
    finally:
        conn.close()
    return {r["source_name"]: dict(r) for r in rows}


def frame_fingerprint(frame):
    """Stable content fingerprint without duplicating a potentially large frame."""
    import pandas as pd
    if frame is None:
        return ""
    try:
        value_hash = pd.util.hash_pandas_object(frame, index=True).values.tobytes()
        meta = json.dumps(
            {"columns": [str(c) for c in frame.columns], "dtypes": [str(x) for x in frame.dtypes]},
            ensure_ascii=False, separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(meta + value_hash).hexdigest()
    except Exception:
        logger.debug("Fast frame fingerprint failed; using the JSON fingerprint", exc_info=True)
        payload = frame.to_json(orient="records", date_format="iso", force_ascii=False, default_handler=str)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def snapshot_fingerprint(source_name):
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT data_fingerprint FROM source_snapshot WHERE source_name=?", (str(source_name),)
        ).fetchone()
        return row[0] if row and row[0] else ""
    finally:
        conn.close()


# Columns that held dates in older snapshots written before dtype metadata existed.
_LEGACY_DATETIME_COLUMNS = {"data", "consegna", "data_uscita", "data_qualita", "batch_start", "batchdt", "sheet_date"}


def _column_meta(frame):
    return json.dumps(
        {"columns": [str(c) for c in frame.columns], "dtypes": {str(c): str(t) for c, t in frame.dtypes.items()}},
        ensure_ascii=False, separators=(",", ":"),
    )


def _apply_frame_metadata(frame, meta_json):
    """Restore column order and datetime columns for both compact and legacy snapshots."""
    import pandas as pd
    meta = {}
    if meta_json:
        try:
            meta = json.loads(meta_json) or {}
        except (TypeError, ValueError):
            meta = {}
    columns = [c for c in meta.get("columns", [])]
    dtypes = meta.get("dtypes", {}) if isinstance(meta.get("dtypes", {}), dict) else {}
    if columns:
        for column in columns:
            if column not in frame.columns:
                frame[column] = None
        frame = frame[columns]
    for column in frame.columns:
        dtype = dtypes.get(str(column), "")
        is_date = dtype.startswith("datetime64") if dtypes else str(column).casefold() in _LEGACY_DATETIME_COLUMNS
        if is_date:
            series = frame[column]
            if pd.api.types.is_numeric_dtype(series):
                # pandas' to_json writes datetimes as epoch MILLISECONDS unless date_format="iso"
                # is given (older blobs, other tools). to_datetime would read bare numbers as
                # nanoseconds and land in January 1970.
                frame[column] = pd.to_datetime(series, unit="ms", errors="coerce")
            else:
                frame[column] = pd.to_datetime(series, errors="coerce")
    return frame


def _restore_frame(records, meta_json):
    """Rebuild old row-per-JSON snapshots, restoring column order and dates."""
    import pandas as pd
    meta = {}
    if meta_json:
        try:
            meta = json.loads(meta_json) or {}
        except (TypeError, ValueError):
            meta = {}
    columns = [c for c in meta.get("columns", [])]
    frame = pd.DataFrame(records, columns=columns or None) if columns else pd.DataFrame(records)
    return _apply_frame_metadata(frame, meta_json)


def _write_snapshot(conn, source_name, frame, source_path=None):
    """Write one snapshot inside the transaction already open on *conn*; it never commits or rolls back.

    Returns True when the stored data changed (False when the content is identical and only the file
    metadata was refreshed).  The caller owns BEGIN / COMMIT / ROLLBACK, so several snapshots can share
    one transaction (see save_frame_caches) while save_frame_cache keeps its one-snapshot behaviour.
    """
    source_name = str(source_name)
    fingerprint = frame_fingerprint(frame)
    mtime_ns = None
    if source_path:
        try:
            mtime_ns = os.stat(source_path).st_mtime_ns
        except OSError:
            pass
    saved_at = datetime.now().isoformat(timespec="seconds")
    previous = conn.execute(
        "SELECT data_fingerprint, payload_json FROM source_snapshot WHERE source_name=?", (source_name,)
    ).fetchone()
    changed = not previous or (previous["data_fingerprint"] or "") != fingerprint
    needs_migration = bool(previous and previous["payload_json"] is None)

    if not changed and not needs_migration:
        conn.execute(
            "UPDATE source_snapshot SET source_path=?, source_mtime_ns=?, saved_at=?, row_count=? WHERE source_name=?",
            (str(source_path) if source_path else None, mtime_ns, saved_at, int(len(frame)), source_name),
        )
        return False

    # Use pandas' vectorized serializer rather than Python json.dumps() for
    # every row; this is much faster for large Listini/DFM/warehouse imports.
    payload = frame.to_json(
        orient="records", date_format="iso", force_ascii=False, double_precision=15,
    )
    column_meta = _column_meta(frame)
    conn.execute(
        "INSERT INTO source_snapshot(source_name,schema_version,source_path,source_mtime_ns,row_count,saved_at,data_fingerprint,column_meta,payload_json) "
        "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(source_name) DO UPDATE SET "
        "schema_version=excluded.schema_version, source_path=excluded.source_path, "
        "source_mtime_ns=excluded.source_mtime_ns, row_count=excluded.row_count, "
        "saved_at=excluded.saved_at, data_fingerprint=excluded.data_fingerprint, "
        "column_meta=excluded.column_meta, payload_json=excluded.payload_json",
        (source_name, 3, str(source_path) if source_path else None, mtime_ns, int(len(frame)),
         saved_at, fingerprint, column_meta, payload),
    )
    # Compact payload is canonical after this write; remove duplicate legacy rows.
    conn.execute("DELETE FROM source_snapshot_row WHERE source_name=?", (source_name,))
    conn.execute("DELETE FROM frame_cache WHERE source_name=?", (source_name,))
    return changed


def save_frame_cache(source_name, frame, source_path=None):
    """Persist a normalized source as one compact JSON payload in SQLite.

    A stable fingerprint lets an identical upload update only file metadata. When
    content changes, replacement of the payload and metadata is atomic. Older
    row-per-JSON snapshots are migrated on the next save or read.
    """
    if frame is None:
        return False
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        changed = _write_snapshot(conn, source_name, frame, source_path)
        conn.commit()
        return changed
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_frame_caches(items):
    """Save several snapshots in ONE transaction: all of them are stored, or none is.

    *items* is an iterable of ``(source_name, frame, source_path)`` tuples.  Returns
    ``{source_name: changed}``.  Any failure rolls everything back and is re-raised, so a
    multi-snapshot import (DFM: one snapshot per customer prefix + the Articolo/Colore pairs)
    can never end half-saved.
    """
    items = [(str(name), frame, path) for name, frame, path in items if frame is not None]
    if not items:
        return {}
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        result = {name: _write_snapshot(conn, name, frame, path) for name, frame, path in items}
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def delete_frame_cache(source_name):
    """Remove one snapshot (every storage form of it); True when something was removed."""
    source_name = str(source_name)
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        removed = 0
        for table in ("source_snapshot", "source_snapshot_row", "frame_cache"):
            removed += conn.execute(f"DELETE FROM {table} WHERE source_name=?", (source_name,)).rowcount
        conn.commit()
        return removed > 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def snapshot_meta(source_name):
    """(source_path, source_mtime_ns) a snapshot was built from; {} if there is none."""
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT source_path, source_mtime_ns FROM source_snapshot WHERE source_name=?", (str(source_name),)
        ).fetchone()
    finally:
        conn.close()
    return {"source_path": row["source_path"], "source_mtime_ns": row["source_mtime_ns"]} if row else {}


def replace_snapshot(source_name, frame, source_path=None):
    """Alias used by upload reconciliation code; returns whether data changed."""
    return save_frame_cache(source_name, frame, source_path=source_path)


def load_frame_cache(source_name):
    """Load one normalized source, using compact JSON and migrating old snapshots lazily."""
    import pandas as pd
    source_name = str(source_name)
    conn = get_conn()
    try:
        snapshot = conn.execute(
            "SELECT schema_version, column_meta, payload_json FROM source_snapshot WHERE source_name=?",
            (source_name,),
        ).fetchone()
        if snapshot:
            meta_json = snapshot["column_meta"]
            payload = snapshot["payload_json"]
            if payload is not None:
                try:
                    frame = pd.read_json(StringIO(payload), orient="records", convert_dates=False, dtype=False)
                    frame = _apply_frame_metadata(frame, meta_json)
                    # Migrate payloads written before column metadata was added.
                    # Legacy date names are restored above and then recorded so
                    # future reads do not need heuristics.
                    if not meta_json:
                        conn.execute(
                            "UPDATE source_snapshot SET column_meta=?, schema_version=3 WHERE source_name=?",
                            (_column_meta(frame), source_name),
                        )
                        conn.commit()
                    return frame
                except (TypeError, ValueError, json.JSONDecodeError):
                    return None

            # Legacy version stored one JSON document per row. Decode once, then
            # persist the vectorized representation so later launches are fast.
            rows = conn.execute(
                "SELECT row_json FROM source_snapshot_row WHERE source_name=? ORDER BY row_number",
                (source_name,),
            ).fetchall()
            try:
                frame = _restore_frame([json.loads(row["row_json"]) for row in rows], meta_json)
                payload = frame.to_json(
                    orient="records", date_format="iso", force_ascii=False, double_precision=15,
                )
                conn.execute("BEGIN IMMEDIATE")
                current = conn.execute(
                    "SELECT payload_json FROM source_snapshot WHERE source_name=?", (source_name,)
                ).fetchone()
                if current and current["payload_json"] is None:
                    conn.execute(
                        "UPDATE source_snapshot SET payload_json=?, column_meta=?, schema_version=3 WHERE source_name=?",
                        (payload, _column_meta(frame), source_name),
                    )
                    conn.execute("DELETE FROM source_snapshot_row WHERE source_name=?", (source_name,))
                    conn.commit()
                else:
                    conn.rollback()
                return frame
            except (TypeError, ValueError, json.JSONDecodeError):
                return None

        row = conn.execute("SELECT data_json FROM frame_cache WHERE source_name=?", (source_name,)).fetchone()
        if not row:
            return None
        try:
            legacy_frame = pd.read_json(
                StringIO(row["data_json"]), orient="records",
                convert_dates=sorted(_LEGACY_DATETIME_COLUMNS), dtype=False,
            )
            return _apply_frame_metadata(legacy_frame, None)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
    finally:
        conn.close()

def save_codes(df):
    """df must have columns: articolo_filato, titolo"""
    conn = get_conn()
    try:
        conn.execute("DELETE FROM codes")
        conn.executemany(
            "INSERT OR REPLACE INTO codes (articolo_filato, titolo) VALUES (?, ?)",
            list(df[["articolo_filato", "titolo"]].itertuples(index=False, name=None)),
        )
        conn.commit()
    finally:
        conn.close()


def load_codes():
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM codes").fetchall()
    finally:
        conn.close()
    return {r["articolo_filato"]: r["titolo"] for r in rows}


def get_all_states():
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM partita_state").fetchall()
    finally:
        conn.close()
    return {r["partita"]: dict(r) for r in rows}


def upsert_states(rows):
    """
    rows: list of dicts matching partita_state columns. Each row must already
    carry the `old_comment` and `new_comment` decided by
    situazione_logic.compute_situation() (which uses the previous
    new_comment, fetched via get_all_states(), as its `old_comment` input).
    This function just persists them and reports counts for the UI.
    Returns (added_count, updated_count, unchanged_count)
    """
    conn = get_conn()
    try:
        existing = {r["partita"]: dict(r) for r in conn.execute("SELECT * FROM partita_state").fetchall()}

        added, updated, unchanged = 0, 0, 0
        now = datetime.now().isoformat(timespec="seconds")
        for row in rows:
            partita = row["partita"]
            if not str(partita or "").strip():
                continue  # never persist a row with no Partita -- it can't be tracked meaningfully
            old_comment = row.get("old_comment", "")
            new_comment = row.get("new_comment", "")
            prev = existing.get(partita)

            if prev is None:
                added += 1
            elif prev["new_comment"] == new_comment:
                unchanged += 1
            else:
                updated += 1

            conn.execute(
                """INSERT INTO partita_state
                   (partita, cliente, articolo, titolo, codice, colore, ordine, riga, data, consegna,
                    rocche, mc, comment, cq, bagno, tinto, planedate, data_qualita, data_uscita, custom,
                    days_in_qc, ritardo_consegna, old_comment, new_comment, prezzo, last_seen_at, row_hash)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(partita) DO UPDATE SET
                     cliente=excluded.cliente, articolo=excluded.articolo, titolo=excluded.titolo,
                     codice=excluded.codice, colore=excluded.colore, ordine=excluded.ordine,
                     riga=excluded.riga, data=excluded.data, consegna=excluded.consegna,
                     rocche=excluded.rocche, mc=excluded.mc, comment=excluded.comment,
                     cq=excluded.cq, bagno=excluded.bagno, tinto=excluded.tinto,
                     planedate=excluded.planedate, data_qualita=excluded.data_qualita,
                     data_uscita=excluded.data_uscita, custom=excluded.custom,
                     days_in_qc=excluded.days_in_qc,
                     ritardo_consegna=excluded.ritardo_consegna,
                     old_comment=excluded.old_comment, new_comment=excluded.new_comment,
                     prezzo=excluded.prezzo,
                     last_seen_at=excluded.last_seen_at, row_hash=excluded.row_hash
                """,
                (partita, row.get("cliente", ""), row.get("articolo", ""), row.get("titolo", ""),
                 row.get("codice", ""), row.get("colore", ""), row.get("ordine", ""), row.get("riga", ""),
                 row.get("data", ""), row.get("consegna", ""), row.get("rocche", ""), row.get("mc", ""),
                 row.get("comment", ""), row.get("cq", ""), row.get("bagno", ""), row.get("tinto", ""),
                 row.get("planedate", ""), row.get("data_qualita", ""), row.get("data_uscita", ""),
                 row.get("custom", ""), row.get("days_in_qc", ""), row.get("ritardo_consegna", ""),
                 old_comment, new_comment, row.get("prezzo", ""), now, row.get("row_hash", "")),
            )

        conn.commit()
    finally:
        conn.close()
    return added, updated, unchanged


def remove_states_not_in(partite):
    """Remove saved batches that no longer exist in the current Wincoint file."""
    keep = {str(p).strip() for p in partite if str(p).strip()}
    conn = get_conn()
    try:
        if keep:
            placeholders = ",".join("?" for _ in keep)
            cursor = conn.execute(
                f"DELETE FROM partita_state WHERE partita NOT IN ({placeholders})",
                tuple(keep),
            )
        else:
            cursor = conn.execute("DELETE FROM partita_state")
        removed = cursor.rowcount
        conn.commit()
    finally:
        conn.close()
    return removed
