"""PlanningUpdater.exe entry point.

A small, visible application component (not a generated script).  It runs only after Planning has exited and:

1. validates the complete package before anything installed is touched;
2. keeps the installed version intact until a byte-for-byte VERIFIED backup exists;
3. replaces the application files (stale ones removed, user data kept) and verifies every installed file against the package, then writes the version;
4. starts Planning (as the normal user even when this process is elevated) and waits for an explicit health marker that Planning
   writes once its pages are built - a running process alone does not count;
5. on any failure restores the backup, REMOVES what the new version added, VERIFIES the result against the backup, starts the
   previous version and tells the user what happened (a Windows message box, the failure note and the log).

Nothing here disables, bypasses or hides from security software; every blocked file operation is logged with the path and the Windows error.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile


HEALTH_WAIT_SECONDS = 180          # the first start of a new version is slow while the antivirus scans its files
START_ATTEMPTS = 3                 # a start that crashes at once (e.g. a file still locked by the antivirus scan) is tried again
START_RETRY_DELAY = 5.0
HEALTH_REQUEST_NAME = "update_health_request.txt"      # Planning reads it at start-up when it was not started by this process directly
SECURITY_EVENT_HINT = (
    "To see what stopped it, open Windows Security > Virus & threat protection > Protection history (or the protection history / "
    "quarantine of your antivirus) and look at the events of the last minutes for the file named above. "
    "Please do not turn the protection off."
)


# ------------------------------------------------------------------ places, logging, messages
def local_data_dir() -> Path:
    """%LOCALAPPDATA%\\Planning - where Planning keeps its data, the failure note and the update log (never inside the install folder)."""
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Planning"


def log_path(value: str | None) -> Path:
    if value:
        return Path(value)
    return local_data_dir() / "logs" / "updater.log"


def configure_logging(path: Path) -> logging.Logger:
    path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("PlanningUpdater")
    logger.setLevel(logging.DEBUG)
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


def show_message(title: str, text: str) -> None:
    """A standard Windows message box (user32.MessageBoxW): the updater has no console, so this is how it tells the user."""
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 | 0x10000)          # MB_ICONERROR | MB_SETFOREGROUND
    except (AttributeError, OSError):
        pass                                                                          # not Windows (tests): the log and the note remain


def os_error_text(error: BaseException) -> str:
    if isinstance(error, OSError) and getattr(error, "winerror", None):
        return f"Windows error {error.winerror}: {error.strerror}"
    return f"{type(error).__name__}: {error}"


# ------------------------------------------------------------------ the old program
def process_is_running(pid: int) -> bool:
    """True while process *pid* exists.  An 'access denied' answer means it exists (an elevated process)."""
    if pid <= 0:
        return False
    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid)                            # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5                                      # ERROR_ACCESS_DENIED: it exists, we may not open it
        try:
            code = ctypes.c_ulong()
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def wait_for_parent(pid: int, logger: logging.Logger, *, is_running=process_is_running, sleep=time.sleep, attempts: int = 90) -> bool:
    """Wait until Planning (*pid*) has exited.  True = it is gone; False = it is still running after the wait (nothing may be replaced)."""
    if not pid:
        return True
    for attempt in range(attempts):
        if not is_running(pid):
            logger.info("Parent process %s has exited (attempt %s)", pid, attempt + 1)
            sleep(2)                                                                 # let the OS release the file locks
            return True
        sleep(1)
    logger.error("Parent process %s did not exit within the wait period", pid)
    return False


def safe_extract(source: Path, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source) as archive:
        members = archive.infolist()
        root = destination.resolve()
        for member in members:
            target = (destination / member.filename).resolve()
            if target != root and root not in target.parents:
                raise RuntimeError(f"unsafe ZIP member path: {member.filename}")
        archive.extractall(destination)
    executables = sorted(destination.rglob("Planning.exe"), key=lambda p: len(p.parts))
    if not executables:
        raise RuntimeError("The update package does not contain Planning.exe.")
    app_root = executables[0].parent
    internal = app_root / "_internal"
    if not any(internal.glob("python3*.dll")):
        raise RuntimeError("The update package is incomplete: _internal\\python3*.dll is missing.")
    if not any(internal.glob("base_library.zip")):
        raise RuntimeError("The update package is incomplete: _internal\\base_library.zip is missing.")
    if not (app_root / "PlanningUpdater.exe").is_file():
        raise RuntimeError("The update package is incomplete: PlanningUpdater.exe is missing (the next update could not run).")
    return app_root


def _digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def file_map(root: Path) -> dict[str, tuple[int, str]]:
    """{relative path: (size, SHA-256)} for every file, '/'-separated (so a path with a different case or form compares by its parts)."""
    return {p.relative_to(root).as_posix(): (p.stat().st_size, _digest(p)) for p in sorted(root.rglob("*")) if p.is_file()}


def differences(expected: dict, actual: dict, *, extras: bool = False) -> list[str]:
    """What is missing or different in *actual* compared with *expected* (and, with extras, what is there that should not be)."""
    problems = [f"missing: {name}" if name not in actual else f"different content: {name}"
                for name, value in expected.items() if actual.get(name) != value]
    if extras:
        problems += [f"unexpected: {name}" for name in actual if name not in expected]
    return problems


def snapshot(source: Path, destination: Path) -> None:
    """Copy the installed version to *destination* and verify every file's path and content; any problem stops the update."""
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination)
    source_files = sorted(p.relative_to(source) for p in source.rglob("*") if p.is_file())
    backup_files = sorted(p.relative_to(destination) for p in destination.rglob("*") if p.is_file())
    if source_files != backup_files:
        raise RuntimeError("The backup could not be verified; no installed files were changed.")
    for relative in source_files:
        if (source / relative).read_bytes() != (destination / relative).read_bytes():
            raise RuntimeError(f"The backup failed verification for {relative}")


def _is_persistent_user_data(relative: Path) -> bool:
    """Keep operator data if it happens to live beside the installed EXE."""
    if any(part.casefold() in {"settings", "user_data", "userdata", "logs", "backups"}
           for part in relative.parts):
        return True
    return relative.suffix.casefold() in {".db", ".sqlite", ".sqlite3"}


def _remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _sync_package_tree(source: Path, target: Path, relative: Path = Path()) -> None:
    """Mirror packaged application files while retaining user data and SQLite files.

    Stale application files are removed so an upgrade cannot leave modules/DLLs
    from an older release. Persistent user data is deliberately excluded.
    """
    target.mkdir(parents=True, exist_ok=True)
    source_names = {item.name for item in source.iterdir()}
    for existing in list(target.iterdir()):
        rel = relative / existing.name
        if existing.name not in source_names and not _is_persistent_user_data(rel):
            _remove_path(existing)

    for item in source.iterdir():
        destination = target / item.name
        rel = relative / item.name
        if item.is_dir():
            if destination.exists() and not destination.is_dir():
                _remove_path(destination)
            destination.mkdir(parents=True, exist_ok=True)
            _sync_package_tree(item, destination, rel)
        else:
            if destination.exists() and destination.is_dir():
                _remove_path(destination)
            _copy_file_with_retry(item, destination)


def copy_package(source: Path, target: Path) -> None:
    _sync_package_tree(source, target)


def _copy_file_with_retry(src: Path, dst: Path, retries: int = 5, delay: float = 2.0) -> None:
    """Copy a single file, retrying on PermissionError (locked by antivirus or OS)."""
    for attempt in range(retries):
        try:
            shutil.copy2(src, dst)
            return
        except PermissionError as exc:
            logging.getLogger("PlanningUpdater").warning("Could not write %s (attempt %s of %s): %s", dst, attempt + 1, retries, os_error_text(exc))
            # Windows locks a running .exe against overwrite, but allows renaming it.
            if dst.exists() and dst.suffix.lower() == ".exe":
                old = dst.with_name(f"{dst.name}.{os.getpid()}.old")
                try:
                    old.unlink(missing_ok=True)
                    dst.rename(old)
                    shutil.copy2(src, dst)
                    return
                except OSError:
                    pass
            if attempt == retries - 1:
                raise
            time.sleep(delay)


def _copy_tree_with_retry(src: Path, dst: Path) -> None:
    """Copy a directory tree, retrying individual files on PermissionError."""
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        destination = dst / item.name
        if item.is_dir():
            _copy_tree_with_retry(item, destination)
        else:
            _copy_file_with_retry(item, destination)


def _without_user_data(files: dict) -> dict:
    """The file map without persistent user data: it is kept on purpose and may legitimately differ from the package or the backup."""
    return {name: value for name, value in files.items() if not _is_persistent_user_data(Path(name))}


def verify_installed(package: Path, target: Path) -> None:
    """Every file of the package must be in the install folder with the same content (version.txt is written afterwards)."""
    expected = {k: v for k, v in file_map(package).items() if k != "version.txt"}
    problems = differences(_without_user_data(expected), _without_user_data(file_map(target)))
    if problems:
        raise RuntimeError(f"{len(problems)} installed file(s) do not match the package, for example {problems[0]}")


def restore_backup(backup: Path, target: Path, logger: logging.Logger, *, attempts: int = 3, delay: float = 2.0) -> bool:
    """Put the backup back (what the new version added is removed, user data is kept) and VERIFY the result against the backup.  True = fully restored."""
    expected = _without_user_data(file_map(backup))
    problems: list[str] = ["not started"]
    for attempt in range(attempts):
        try:
            copy_package(backup, target)
        except OSError as exc:
            logger.error("Restoring from %s failed (attempt %s): %s", backup, attempt + 1, os_error_text(exc))
        problems = differences(expected, _without_user_data(file_map(target)), extras=True)
        if not problems:
            logger.info("Rolled back to the previous version (verified against the backup: %s files)", len(expected))
            return True
        logger.error("Rollback attempt %s: %s problem(s), for example %s", attempt + 1, len(problems), problems[0])
        if attempt < attempts - 1:
            time.sleep(delay)
    logger.error("Rollback incomplete: %s problem(s), for example %s. The backup stays in %s", len(problems), problems[0], backup)
    return False


def write_version(target: Path, version: str) -> None:
    temporary = target / f".version.{os.getpid()}.tmp"
    temporary.write_text(version.lstrip("vV").strip() + "\n", encoding="ascii", newline="\n")
    temporary.replace(target / "version.txt")
    actual = (target / "version.txt").read_text(encoding="ascii").strip()
    if actual != version.lstrip("vV").strip():
        raise RuntimeError("version.txt verification failed")


def health_marker_path() -> Path:
    """Where Planning writes its start-up marker: a file in the user's Planning data folder (%LOCALAPPDATA%\\Planning\\update_health).

    Planning runs with normal user rights even when this updater is elevated, and a folder inside the user's own profile gives it
    write access (the folder inherits the profile's permissions, unlike a mkdtemp() folder).  The name carries this process id,
    so two updates can never mistake each other's marker."""
    return local_data_dir() / "update_health" / f"planning_started_{os.getpid()}.ok"


def _remove_health_marker(health: Path) -> None:
    try:
        health.unlink(missing_ok=True)
        health.parent.rmdir()                                      # only succeeds when nothing else is waiting in it
    except OSError:
        pass


def must_refuse_without_admin(platform: str, elevated: bool) -> bool:
    """An update always needs administrator rights on Windows; the updater does not start without them (it is normally started
    through the UAC prompt by Planning, so this only stops a manual start of PlanningUpdater.exe without administrator rights)."""
    return platform == "win32" and not elevated


def is_elevated() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _stop_process(process, logger: logging.Logger, timeout: float = 15.0) -> None:
    """End a Planning that was started by this updater and WAIT until it is gone: its files are locked while it runs, so a rollback
    started earlier could not replace them (an incomplete rollback, and two versions open at the same time)."""
    try:
        process.terminate()
    except OSError:
        pass
    wait = getattr(process, "wait", None)
    if wait is None:
        return
    try:
        wait(timeout=timeout)
    except Exception:  # noqa: BLE001 -- subprocess.TimeoutExpired: it did not end, force it
        logger.warning("Planning (PID %s) did not end after terminate; killing it", getattr(process, "pid", "?"))
        try:
            process.kill()
            wait(timeout=timeout)
        except Exception:  # noqa: BLE001
            logger.error("Planning (PID %s) could not be stopped", getattr(process, "pid", "?"))


def _stop_shell_started(exe: Path, logger: logging.Logger) -> None:
    """The shell started Planning (no process handle): end the Planning.exe of this install folder through Windows' own taskkill."""
    if os.name != "nt":
        return
    try:
        result = subprocess.run(["taskkill", "/F", "/T", "/IM", exe.name], capture_output=True, text=True, timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        logger.info("taskkill %s -> code %s %s", exe.name, result.returncode, (result.stdout or result.stderr).strip())
    except (OSError, subprocess.SubprocessError) as exc:
        logger.error("Could not end %s: %s", exe.name, os_error_text(exc))
    time.sleep(2)                                                                    # let the OS release the file locks


def launch_and_check(exe: Path, working_dir: Path, health_file: Path, logger: logging.Logger) -> bool:
    """Start Planning and wait for its health marker.  An elevated updater starts it THROUGH THE SHELL so that it runs as the normal user.

    A start that crashes at once is repeated (START_ATTEMPTS): while the antivirus scans the newly written files the first start can fail.
    Whenever this returns False, the Planning it started has been stopped, so a rollback can replace its files."""
    request = local_data_dir() / HEALTH_REQUEST_NAME
    environment = os.environ.copy()
    # A user's system Python variables can point the embedded interpreter at a
    # different stdlib and produce "Failed to import encodings module".
    # PyInstaller supplies its own interpreter and must not inherit them.
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONPLATLIBDIR"):
        environment.pop(name, None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PLANNING_UPDATE_HEALTH_FILE"] = str(health_file)
    try:
        for attempt in range(START_ATTEMPTS):
            health_file.unlink(missing_ok=True)
            try:
                request.parent.mkdir(parents=True, exist_ok=True)
                request.write_text(str(health_file), encoding="utf-8")
            except OSError as exc:
                logger.warning("Could not write the health request %s: %s", request, os_error_text(exc))
            process = None
            try:
                if is_elevated():
                    subprocess.Popen(["explorer.exe", str(exe)], cwd=working_dir, close_fds=True)
                    logger.info("Started %s through the shell (normal user rights); waiting for health marker %s", exe, health_file)
                else:
                    process = subprocess.Popen([str(exe)], cwd=working_dir, env=environment, close_fds=True)
                    logger.info("Started %s as PID %s; waiting for health marker %s", exe, process.pid, health_file)
            except OSError as exc:
                logger.error("Could not start %s: %s", exe, os_error_text(exc))
                return False
            crashed = False
            for _ in range(HEALTH_WAIT_SECONDS):
                if health_file.is_file():
                    return True
                if process is not None and process.poll() is not None:
                    logger.error("Planning exited before the health check, code %s (start %s of %s)", process.returncode, attempt + 1, START_ATTEMPTS)
                    crashed = process.returncode not in (0, None)
                    break
                time.sleep(1)
            else:
                logger.error("Planning did not create the startup health marker within %s s", HEALTH_WAIT_SECONDS)
                if process is not None:
                    _stop_process(process, logger)
                else:
                    _stop_shell_started(exe, logger)
                return False
            if not crashed or attempt == START_ATTEMPTS - 1:
                return False
            time.sleep(START_RETRY_DELAY)
        return False
    finally:
        request.unlink(missing_ok=True)


def _write_failure_note(args, reason: str, state: str, backup: Path, restarted: bool | None) -> None:
    notice = local_data_dir() / "update_failed.txt"
    try:
        notice.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"version={args.version}", f"reason={' '.join(str(reason).split())}", f"state={state}", f"backup={backup}", f"log={log_path(args.log)}"]
        if restarted is not None:
            lines.append(f"restarted={'yes' if restarted else 'no'}")
        notice.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass


def _user_text(args, reason: str, state: str, backup: Path, restarted: bool | None) -> str:
    if state == "incomplete":
        status = f"The previous version could NOT be restored completely. A full copy of it is in:\n{backup}"
    elif state == "restored":
        status = "The previous version was restored and checked" + (" and is running again." if restarted else ", but it could not be started automatically - please start Planning yourself.")
    else:
        status = "Nothing was changed."
    return (f"Planning could not be updated to {args.version}.\n\n{reason}\n\n{status}\n\n"
            f"{SECURITY_EVENT_HINT}\n\nDetails: {log_path(args.log)}")


def run(args: argparse.Namespace) -> int:
    logger = configure_logging(log_path(args.log))
    cancel = Path(args.cancel_marker) if getattr(args, "cancel_marker", None) else None
    if args.started_marker:
        Path(args.started_marker).write_text(f"PlanningUpdater started pid={os.getpid()}\n", encoding="utf-8")
    logger.info("PlanningUpdater %s started: install %s, backup %s, package %s", args.version, args.install_dir, args.backup_dir, args.zip)
    target = Path(args.install_dir).resolve()
    backup = Path(args.backup_dir).resolve()
    stage = Path(tempfile.mkdtemp(prefix="PlanningUpdater_"))
    # NOT inside `stage`: mkdtemp gives that folder an owner-only ACL, and Planning is started with normal user rights (through the
    # shell) by this elevated updater, so it could not write its marker there ("Permission denied: planning_started.ok").
    health = health_marker_path()
    backup_ready = changed = False
    try:
        if cancel and cancel.exists():
            logger.info("The program withdrew this update before it began; nothing was changed.")
            return 0
        if not wait_for_parent(args.parent_pid, logger):
            raise RuntimeError("Planning is still running (another window or another user session?) - close it and try again.")
        if cancel and cancel.exists():
            logger.info("The program withdrew this update; nothing was changed.")
            return 0
        source = safe_extract(Path(args.zip), stage / "package")
        logger.info("Validated update package %s from %s", args.version, source)
        snapshot(target, backup)
        backup_ready = True
        logger.info("Backup verified: %s", backup)
        changed = True
        copy_package(source, target)
        verify_installed(source, target)
        write_version(target, args.version)
        logger.info("Installed files verified; version.txt now says %s", args.version)
        if not launch_and_check(target / "Planning.exe", target, health, logger):
            raise RuntimeError("The new version did not pass its startup health check")
        logger.info("Update to %s completed successfully", args.version)
        Path(args.zip).unlink(missing_ok=True)
        return 0
    except Exception as exc:  # noqa: BLE001 -- any failure ends in a rollback, a note and a message
        logger.exception("Update failed: %s", exc)
        state, restarted = "untouched", None
        if backup_ready and changed:
            try:
                state = "restored" if restore_backup(backup, target, logger) else "incomplete"
                restarted = launch_and_check(target / "Planning.exe", target, health, logger)
                logger.info("The previous version %s", "is running again" if restarted else "could not be started")
            except Exception:  # noqa: BLE001
                logger.exception("Rollback failed")
                state = "incomplete"
        _write_failure_note(args, str(exc), state, backup, restarted)
        show_message("Planning update", _user_text(args, str(exc), state, backup, restarted))
        return 1
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        _remove_health_marker(health)


def main() -> int:
    parser = argparse.ArgumentParser(description="Planning application updater")
    parser.add_argument("--zip", required=True)
    parser.add_argument("--install-dir", required=True)
    parser.add_argument("--backup-dir", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--parent-pid", type=int, default=0)
    parser.add_argument("--log")
    parser.add_argument("--started-marker")
    parser.add_argument("--cancel-marker")
    args = parser.parse_args()
    if must_refuse_without_admin(sys.platform, is_elevated()):
        logger = configure_logging(log_path(args.log))
        logger.error("PlanningUpdater was started without administrator rights; nothing was changed")
        show_message("Planning update", "The update needs administrator rights, so nothing was changed.\n\n"
                                        "Start the update again from Planning and approve the Windows administrator prompt.")
        return 3
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
