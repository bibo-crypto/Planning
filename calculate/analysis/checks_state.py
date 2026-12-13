"""Checks on the program's own state: what was loaded, from which file, and what the program shows from it."""
from __future__ import annotations

import os
import re
from collections import defaultdict
from datetime import datetime, timedelta


from calculate.analysis.findings import Examples, Finding, Severity
from calculate.analysis.inputs import ProgramState, parse_stamp
from calculate.analysis.settings import AnalysisSettings
from utility import source_hub

AREA = "Program state"
# sources that change every day; the rest (Articoli, Listini, Densità) change rarely
DAILY_SOURCES = ("produzione", "copertura", "wincoint", "dfm", "uscita", "qualita", "magazino", "lotti")
_FILE_SLACK = timedelta(seconds=90)      # a file saved while it is being uploaded is not "newer"


def _pages_using(source: str) -> list[str]:
    return sorted(page for page, sources in source_hub.PAGE_SOURCES.items() if source in sources)


def check_sources_loaded(state: ProgramState, settings: AnalysisSettings) -> list[Finding]:
    findings = []
    for key, (_button, long_name) in source_hub.SOURCES.items():
        if state.ready.get(key, True):
            continue
        pages = _pages_using(key)
        findings.append(Finding(
            check=f"state.not_loaded.{key}", area=AREA, source=key,
            severity=Severity.MEDIUM if "overview" in pages else Severity.LOW,
            title=f"{long_name} has not been loaded",
            detail=f"These pages read it and are incomplete without it: {', '.join(pages) or 'none'}.",
            action=f"Upload the {long_name} file.", count=1,
        ))
    return findings


def check_files_on_disk(state: ProgramState, settings: AnalysisSettings) -> list[Finding]:
    missing = {key: path for key, path in state.paths.items()
               if path and state.ready.get(key, False) and not os.path.isfile(path)}
    if not missing:
        return []
    count = len(missing)
    return [Finding(
        check="state.files_not_on_disk", area=AREA, severity=Severity.LOW,
        title=f"{count} source file{'' if count == 1 else 's'} no longer on disk: {', '.join(missing)}",
        detail=("The program keeps the data, so its pages still work, but this analysis could not check the file itself "
                "(duplicates, impossible dates, shifted cells) and the Production figures need the PRODUZIONE file. The program "
                "stores the path of each file when it is uploaded, so after moving to another computer the files are not at "
                "those paths."),
        action="Upload the current files again on this computer (the program stores their new location), or put them back at the paths shown.",
        count=count,
        examples=Examples.of([f"{key}: {path}" for key, path in missing.items()],
                             [{"Source": key, "Stored path": path, "Suggested fix": "Upload the current file again on this computer"}
                              for key, path in missing.items()]),
    )]


def check_files_newer_than_load(state: ProgramState, settings: AnalysisSettings) -> list[Finding]:
    findings = []
    for key, path in state.existing_files().items():
        uploaded = parse_stamp(state.uploads.get(key, {}).get("uploaded_at"))
        if uploaded is None:
            continue
        modified = datetime.fromtimestamp(os.stat(path).st_mtime)
        if modified > uploaded + _FILE_SLACK:
            findings.append(Finding(
                check=f"state.file_newer.{key}", area=AREA, source=key, severity=Severity.MEDIUM,
                title=f"{key}: the file on disk is newer than the data in the program",
                detail=(f"The file was saved {modified:%d/%m %H:%M}, after it was uploaded ({uploaded:%d/%m %H:%M}). "
                        f"Pages ({', '.join(_pages_using(key))}) show the older data."),
                action="Upload the file again.", count=1, examples=(os.path.basename(path),),
            ))
    return findings


def check_upload_age_and_status(state: ProgramState, settings: AnalysisSettings) -> list[Finding]:
    findings = []
    limit = timedelta(days=settings.stale_days)
    for key, upload in state.uploads.items():
        if not upload:
            continue
        status = str(upload.get("status", "")).lower()
        if status not in {"ok", "success", ""}:
            findings.append(Finding(
                check=f"state.upload_failed.{key}", area=AREA, source=key, severity=Severity.HIGH,
                title=f"{key}: the last upload did not succeed",
                detail=f"Status '{upload.get('status')}': {upload.get('message') or 'no message'}. "
                       "The pages that use it show older data or none.",
                action="Upload the file again and read the message.", count=1,
            ))
        uploaded = parse_stamp(upload.get("uploaded_at"))
        if key in DAILY_SOURCES and uploaded is not None and settings.now - uploaded > limit:
            days = (settings.now - uploaded).days
            findings.append(Finding(
                check=f"state.stale.{key}", area=AREA, source=key,
                severity=Severity.MEDIUM if days > 7 else Severity.LOW,
                title=f"{key}: last upload was {days} days ago",
                detail=f"This source changes every day, so {', '.join(_pages_using(key))} show the plant as it was {days} days ago.",
                action="Export it again from the system and upload it.", count=1,
                examples=(f"uploaded {uploaded:%d/%m/%Y %H:%M}, file {upload.get('file_name') or '?'}",),
            ))
    return findings


def check_situazione_behind_uscita(state: ProgramState, settings: AnalysisSettings) -> list[Finding]:
    """Partite the Uscita data says were shipped, that Situazione still shows as not shipped."""
    states, uscita = state.states, state.uscita
    if states is None or states.empty or uscita is None or uscita.empty:
        return []
    if "partita" not in states.columns or "data_uscita" not in states.columns or "partita" not in uscita.columns:
        return []
    shipped = set(uscita["partita"].astype(str).str.strip())
    rows = states[states["partita"].astype(str).str.strip().isin(shipped)]
    behind = rows[rows["data_uscita"].fillna("").astype(str).str.strip() == ""]
    if behind.empty:
        return []
    return [Finding(
        check="state.situazione_behind_uscita", area=AREA, source="uscita", severity=Severity.MEDIUM,
        title=f"{len(behind)} Partite are shipped in Uscita but Situazione shows no exit date",
        detail=("Situazione was last built before the latest Uscita upload (or it did not pick these Partite up), "
                "so these orders still look open and may raise delay warnings that no longer apply."),
        action="Refresh Situazione; if they stay, check the Contro Magazzino of the exit movement (only 3004/3009 count).",
        count=int(len(behind)),
        examples=Examples.of([f"Partita {p}" for p in behind["partita"]],
                             [{"Partita": p, "Suggested fix": "Refresh Situazione; if it stays, check the Contro Magazzino of its exit movement"}
                              for p in behind["partita"]]),
        page="Situazione",
    )]


_DIGITS = re.compile(r"\d+")


def check_notification_families(state: ProgramState, settings: AnalysisSettings) -> list[Finding]:
    """Alerts that keep coming back are a cause to fix, not a list to clear one by one."""
    families: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for item in state.notifications:
        if item.get("resolved") or item.get("status") in ("resolved", "dismissed"):
            continue
        label = _DIGITS.sub("#", str(item.get("title", ""))).strip()
        families[(str(item.get("category", "Other")), label)].append(item)
    findings = []
    for (category, label), items in sorted(families.items(), key=lambda kv: -len(kv[1])):
        if len(items) < settings.notification_family_open:
            continue
        pages = sorted({str(i.get("page", "")) for i in items if i.get("page")})
        findings.append(Finding(
            check=f"notifications.recurring.{category}.{label[:40]}", area=AREA, severity=Severity.MEDIUM,
            title=f"{len(items)} open alerts of the same kind: {label}",
            detail=(f"Category {category}. When one alert fires this often it is a rule or a source problem, "
                    "not a set of separate cases: fix the cause once instead of clearing each alert."),
            action="Look at the cause shared by these alerts (same customer, article or file) before resolving them one by one.",
            count=len(items), page=pages[0] if pages else "",
            examples=Examples.of([str(i.get("message", ""))[:90] for i in items],
                                 [{"Title": i.get("title", ""), "Message": i.get("message", ""), "Page": i.get("page", ""),
                                   "Created": str(i.get("created_at", ""))[:16]} for i in items]),
        ))
    old = []
    cutoff = settings.now - timedelta(days=settings.notification_open_days)
    for item in state.notifications:
        if item.get("resolved") or item.get("status") in ("resolved", "dismissed"):
            continue
        created = parse_stamp(item.get("created_at"))
        if created is not None and created < cutoff and item.get("severity") == "high":
            old.append(item)
    if old:
        findings.append(Finding(
            check="notifications.old_high", area=AREA, severity=Severity.MEDIUM,
            title=f"{len(old)} high-severity alerts open for more than {settings.notification_open_days} days",
            detail="Alerts that stay open this long are being ignored, which teaches people to ignore the next one.",
            action="Resolve or dismiss them after checking, or lower the rule that raises them.",
            count=len(old),
            examples=Examples.of([str(i.get("title", ""))[:90] for i in old],
                                 [{"Title": i.get("title", ""), "Message": i.get("message", ""), "Page": i.get("page", ""),
                                   "Created": str(i.get("created_at", ""))[:16]} for i in old]),
        ))
    return findings


STATE_CHECKS = (
    check_sources_loaded, check_files_on_disk, check_files_newer_than_load,
    check_upload_age_and_status, check_situazione_behind_uscita, check_notification_families,
)
