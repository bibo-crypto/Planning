"""PlanningUpdater.exe: verified backup, verified rollback, cancel marker, the old program must be gone, normal-user relaunch, real health marker.

Real files and the real functions of updater_main.py are used.  MOCKED here (clearly): the Windows APIs - process lookup
(OpenProcess), the message box (MessageBoxW), the elevation test (IsUserAnAdmin) and starting Planning.exe.  None of this proves
anything about a real Windows machine or a real antivirus; see docs/RELEASE_STEPS.md for what still has to be tried there.
"""
import argparse
import logging
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import updater_main as um
from utility import updater
from utility.health import HEALTH_ENV, write_update_health_marker


REAL_WAIT_FOR_PARENT = um.wait_for_parent                                        # the autouse fixture below replaces it in the module


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.delenv(HEALTH_ENV, raising=False)
    monkeypatch.setattr(um.time, "sleep", lambda seconds: None)                # nothing waits for real
    messages = []
    monkeypatch.setattr(um, "show_message", lambda title, text: messages.append((title, text)))     # MOCKED: the Windows message box
    monkeypatch.setattr(um, "wait_for_parent", lambda pid, logger, **kw: True)                       # MOCKED: the parent has exited
    return messages


def make_install(root: Path) -> Path:
    install = root / "Program Files" / "Planning"
    (install / "_internal" / "data").mkdir(parents=True)
    (install / "Planning.exe").write_bytes(b"OLD-EXE")
    (install / "PlanningUpdater.exe").write_bytes(b"OLD-UPDATER")
    (install / "version.txt").write_text("1.0.0\n")
    (install / "_internal" / "python312.dll").write_bytes(b"PY-OLD" * 100)
    (install / "_internal" / "data" / "map.json").write_text('{"a": 1}')
    return install


def make_zip(root: Path, entries: dict | None = None) -> Path:
    entries = entries if entries is not None else {
        "Planning.exe": b"NEW-EXE", "PlanningUpdater.exe": b"NEW-UPDATER", "_internal/python312.dll": b"PY-NEW" * 100,
        "_internal/base_library.zip": b"STDLIB", "_internal/new_module.pyd": b"NEW", "_internal/data/map.json": b'{"a": 2}'}
    archive = root / "planning.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for name, content in entries.items():
            z.writestr(name, content)
    return archive


def tree(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def args_for(tmp_path, install, archive, **extra):
    values = dict(zip=str(archive), install_dir=str(install), backup_dir=str(tmp_path / "Planning_Backup"), version="9.9.9", parent_pid=1,
                  log=str(tmp_path / "updater.log"), started_marker=str(tmp_path / "started.txt"), cancel_marker=str(tmp_path / "cancel.txt"))
    values.update(extra)
    return argparse.Namespace(**values)


def note(tmp_path) -> dict:
    path = tmp_path / "local" / "Planning" / "update_failed.txt"
    return dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line) if path.exists() else {}


# ------------------------------------------------------------------ the old program must be gone
def test_the_updater_changes_nothing_while_the_old_program_is_still_running(tmp_path, isolated, monkeypatch):
    install = make_install(tmp_path)
    before = tree(install)
    monkeypatch.setattr(um, "wait_for_parent", lambda pid, logger, **kw: False)
    assert um.run(args_for(tmp_path, install, make_zip(tmp_path))) == 1
    assert tree(install) == before and not (tmp_path / "Planning_Backup").exists()           # nothing was touched, not even a backup
    assert note(tmp_path)["state"] == "untouched" and "still running" in note(tmp_path)["reason"]
    assert "Nothing was changed." in isolated[0][1]


def test_the_real_wait_for_parent(monkeypatch):
    log = logging.getLogger("t")
    states = iter([True, True, False])
    assert REAL_WAIT_FOR_PARENT(77, log, is_running=lambda pid: next(states), sleep=lambda s: None) is True
    assert REAL_WAIT_FOR_PARENT(77, log, is_running=lambda pid: True, sleep=lambda s: None, attempts=3) is False      # still running after the wait
    assert REAL_WAIT_FOR_PARENT(0, log) is True                                                                         # no parent to wait for


@pytest.mark.skipif(os.name == "nt", reason="uses the POSIX process table; the Windows branch is not testable here")
def test_process_is_running_on_this_machine():
    assert um.process_is_running(os.getpid()) is True
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    assert um.process_is_running(child.pid) is False and um.process_is_running(0) is False


# ------------------------------------------------------------------ cancel
def test_a_cancelled_update_changes_nothing_and_leaves_no_note(tmp_path, isolated):
    install = make_install(tmp_path)
    before = tree(install)
    (tmp_path / "cancel.txt").write_text("cancelled")
    assert um.run(args_for(tmp_path, install, make_zip(tmp_path))) == 0
    assert tree(install) == before and not (tmp_path / "Planning_Backup").exists() and isolated == [] and note(tmp_path) == {}
    assert "PlanningUpdater started pid=" in (tmp_path / "started.txt").read_text()            # it did start: late


def test_a_cancel_that_arrives_while_waiting_is_honoured(tmp_path, isolated, monkeypatch):
    install = make_install(tmp_path)
    before = tree(install)

    def wait_then_cancel(pid, logger, **kw):
        (tmp_path / "cancel.txt").write_text("cancelled")
        return True

    monkeypatch.setattr(um, "wait_for_parent", wait_then_cancel)
    assert um.run(args_for(tmp_path, install, make_zip(tmp_path))) == 0 and tree(install) == before and isolated == []


# ------------------------------------------------------------------ nothing is touched before the package is valid and the backup verified
@pytest.mark.parametrize("entries, reason", [
    ({"Planning.exe": b"x"}, "python3"),
    ({"Planning.exe": b"x", "_internal/python312.dll": b"d", "_internal/base_library.zip": b"s"}, "PlanningUpdater.exe is missing"),
    ({"readme.txt": b"x"}, "Planning.exe"),
], ids=["exe-only", "no-updater", "no-exe"])
def test_an_incomplete_package_is_refused_before_anything_changes(tmp_path, isolated, entries, reason):
    install = make_install(tmp_path)
    before = tree(install)
    assert um.run(args_for(tmp_path, install, make_zip(tmp_path, entries))) == 1
    assert tree(install) == before and not (tmp_path / "Planning_Backup").exists()
    assert note(tmp_path)["state"] == "untouched" and reason in note(tmp_path)["reason"]


def test_a_backup_that_cannot_be_verified_stops_the_update_before_any_change(tmp_path, isolated, monkeypatch):
    install = make_install(tmp_path)
    before = tree(install)

    def corrupt(source, destination):
        um.shutil.copytree(source, destination)
        (destination / "Planning.exe").write_bytes(b"SILENTLY DIFFERENT")
        raise RuntimeError("The backup failed verification for Planning.exe")

    monkeypatch.setattr(um, "snapshot", corrupt)
    assert um.run(args_for(tmp_path, install, make_zip(tmp_path))) == 1
    assert tree(install) == before and note(tmp_path)["state"] == "untouched"


def test_the_backup_is_verified_by_path_and_by_content(tmp_path, monkeypatch):
    install = make_install(tmp_path)
    um.snapshot(install, tmp_path / "backup")
    assert um.file_map(install) == um.file_map(tmp_path / "backup")
    original = um.shutil.copytree

    def damaged(src, dst, **kw):                                  # a copy that changes one byte of one file
        monkeypatch.setattr(um.shutil, "copytree", original)
        original(src, dst, **kw)
        monkeypatch.setattr(um.shutil, "copytree", damaged)
        (Path(dst) / "_internal" / "python312.dll").write_bytes(b"PY-OLD" * 99 + b"XXXXXX")

    monkeypatch.setattr(um.shutil, "copytree", damaged)
    with pytest.raises(RuntimeError, match="failed verification"):
        um.snapshot(install, tmp_path / "backup2")


# ------------------------------------------------------------------ rollback: verified, and what the new version added is removed
def test_a_failure_while_copying_rolls_back_exactly_and_removes_what_the_new_version_added(tmp_path, isolated, monkeypatch):
    install = make_install(tmp_path)
    before = tree(install)
    real = um._copy_file_with_retry
    state = {"copied": 0}

    def fail_on_the_third(src, dst, *a, **k):
        state["copied"] += 1
        if state["copied"] == 3 and not str(src).startswith(str(tmp_path / "Planning_Backup")):
            raise PermissionError(5, "Access is denied")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(um, "_copy_file_with_retry", fail_on_the_third)
    launched = []
    monkeypatch.setattr(um, "launch_and_check", lambda exe, wd, health, log: launched.append(exe) or True)
    assert um.run(args_for(tmp_path, install, make_zip(tmp_path))) == 1
    assert tree(install) == before, "the installation must be byte for byte the previous version, without a single file of the new one"
    assert launched == [install / "Planning.exe"]                                           # the previous version was started again
    fields = note(tmp_path)
    assert fields["state"] == "restored" and fields["restarted"] == "yes" and "Access is denied" in fields["reason"]
    title, text = isolated[0]
    assert "could not be updated to 9.9.9" in text and "restored and checked and is running again" in text and str(tmp_path / "updater.log") in text
    assert "turn the protection off" in text and "disable" not in text.lower()


def test_a_new_version_that_fails_its_health_check_is_rolled_back_and_verified(tmp_path, isolated, monkeypatch):
    install = make_install(tmp_path)
    before = tree(install)
    results = iter([False, True])                                                           # the new one is unhealthy, the old one starts
    monkeypatch.setattr(um, "launch_and_check", lambda *a: next(results))
    assert um.run(args_for(tmp_path, install, make_zip(tmp_path))) == 1
    assert tree(install) == before and note(tmp_path)["state"] == "restored" and note(tmp_path)["restarted"] == "yes"


def test_a_rollback_that_cannot_be_completed_is_reported_as_incomplete_and_names_the_backup(tmp_path, isolated, monkeypatch):
    install = make_install(tmp_path)
    monkeypatch.setattr(um, "launch_and_check", lambda *a: False)
    monkeypatch.setattr(um, "restore_backup", lambda *a, **k: False)
    assert um.run(args_for(tmp_path, install, make_zip(tmp_path))) == 1
    fields = note(tmp_path)
    assert fields["state"] == "incomplete" and fields["backup"] == str(tmp_path / "Planning_Backup")
    assert "could NOT be restored completely" in isolated[0][1] and str(tmp_path / "Planning_Backup") in isolated[0][1]


def test_restore_backup_removes_added_files_and_folders_and_verifies(tmp_path):
    install = make_install(tmp_path)
    um.snapshot(install, tmp_path / "backup")
    (install / "Planning.exe").write_bytes(b"NEW")
    (install / "_internal" / "added").mkdir()
    (install / "_internal" / "added" / "x.bin").write_bytes(b"x")
    (install / "extra.txt").write_text("x")
    assert um.restore_backup(tmp_path / "backup", install, logging.getLogger("t"), delay=0) is True
    assert um.file_map(install) == um.file_map(tmp_path / "backup") and not (install / "_internal" / "added").exists()


def test_restore_backup_reports_failure_and_deletes_nothing_when_a_file_cannot_be_restored(tmp_path, monkeypatch):
    install = make_install(tmp_path)
    um.snapshot(install, tmp_path / "backup")
    (install / "Planning.exe").write_bytes(b"NEW")
    (install / "extra.txt").write_text("added by the new version")
    monkeypatch.setattr(um, "copy_package", lambda *a: (_ for _ in ()).throw(PermissionError(5, "Access is denied")))
    assert um.restore_backup(tmp_path / "backup", install, logging.getLogger("t"), delay=0) is False
    assert (install / "extra.txt").exists()                                                 # nothing was deleted from an installation that is not restored


def test_the_differences_name_missing_changed_and_unexpected_files():
    assert um.differences({"a": (1, "x"), "b": (2, "y")}, {"a": (1, "x")}) == ["missing: b"]
    assert um.differences({"a": (1, "x")}, {"a": (1, "z")}) == ["different content: a"]
    assert um.differences({"a": (1, "x")}, {"a": (1, "x"), "c": (3, "q")}, extras=True) == ["unexpected: c"]


# ------------------------------------------------------------------ success
def test_a_good_update_verifies_every_installed_file_writes_the_version_with_lf_and_starts_the_new_program(tmp_path, isolated, monkeypatch):
    install = make_install(tmp_path)
    archive = make_zip(tmp_path)
    monkeypatch.setattr(um, "launch_and_check", lambda *a: True)
    assert um.run(args_for(tmp_path, install, archive)) == 0
    now = tree(install)
    assert now["Planning.exe"] == b"NEW-EXE" and now["_internal/new_module.pyd"] == b"NEW" and now["version.txt"] == b"9.9.9\n"      # LF on every platform
    assert not archive.exists() and isolated == [] and note(tmp_path) == {}
    assert tree(tmp_path / "Planning_Backup")["Planning.exe"] == b"OLD-EXE"                  # the previous version stays as the backup


def test_installed_files_that_do_not_match_the_package_fail_the_update(tmp_path, isolated, monkeypatch):
    install = make_install(tmp_path)
    before = tree(install)
    real = um.copy_package

    def copy_then_lose_a_file(source, target):
        real(source, target)
        (target / "_internal" / "new_module.pyd").unlink()                                   # an antivirus removed it right after the copy

    monkeypatch.setattr(um, "copy_package", copy_then_lose_a_file)
    monkeypatch.setattr(um, "launch_and_check", lambda *a: True)
    assert um.run(args_for(tmp_path, install, make_zip(tmp_path))) == 1
    assert tree(install) == before and "do not match the package" in note(tmp_path)["reason"] and "new_module.pyd" in note(tmp_path)["reason"]


# ------------------------------------------------------------------ starting Planning: normal user, real health marker
class FakeProcess:
    pid = 4242
    returncode = None

    def poll(self):
        return None

    def terminate(self):
        pass


def test_an_elevated_updater_starts_planning_through_the_shell_so_it_runs_as_the_normal_user(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(um, "is_elevated", lambda: True)                                     # MOCKED
    health = tmp_path / "stage" / "ok"

    def popen(args, **kwargs):
        calls.append((args, kwargs))
        health.parent.mkdir(parents=True, exist_ok=True)
        health.write_text("ok")                                                              # Planning wrote its marker
        return FakeProcess()

    monkeypatch.setattr(um.subprocess, "Popen", popen)
    assert um.launch_and_check(tmp_path / "Planning.exe", tmp_path, health, logging.getLogger("t")) is True
    assert calls[0][0] == ["explorer.exe", str(tmp_path / "Planning.exe")]                   # not Planning.exe directly: that would be elevated
    assert not (tmp_path / "local" / "Planning" / um.HEALTH_REQUEST_NAME).exists()          # the request file is removed again


def test_a_normal_updater_starts_planning_itself_and_passes_the_health_path(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(um, "is_elevated", lambda: False)
    health = tmp_path / "s" / "ok"

    def popen(args, **kwargs):
        calls.append((args, kwargs))
        assert (tmp_path / "local" / "Planning" / um.HEALTH_REQUEST_NAME).read_text() == str(health)   # the request file exists while waiting
        health.parent.mkdir(parents=True, exist_ok=True)
        health.write_text("ok")
        return FakeProcess()

    monkeypatch.setattr(um.subprocess, "Popen", popen)
    assert um.launch_and_check(tmp_path / "Planning.exe", tmp_path, health, logging.getLogger("t")) is True
    assert calls[0][0] == [str(tmp_path / "Planning.exe")] and calls[0][1]["env"]["PLANNING_UPDATE_HEALTH_FILE"] == str(health)


def test_a_running_process_without_the_health_marker_is_not_healthy(tmp_path, monkeypatch):
    monkeypatch.setattr(um, "is_elevated", lambda: False)
    monkeypatch.setattr(um.subprocess, "Popen", lambda *a, **k: FakeProcess())               # runs for ever, never writes the marker
    assert um.launch_and_check(tmp_path / "Planning.exe", tmp_path, tmp_path / "ok", logging.getLogger("t")) is False


def test_a_program_that_exits_before_its_health_marker_is_not_healthy(tmp_path, monkeypatch):
    class Dead(FakeProcess):
        returncode = 3

        def poll(self):
            return 3

    monkeypatch.setattr(um, "is_elevated", lambda: False)
    monkeypatch.setattr(um.subprocess, "Popen", lambda *a, **k: Dead())
    assert um.launch_and_check(tmp_path / "Planning.exe", tmp_path, tmp_path / "ok", logging.getLogger("t")) is False


def test_a_start_that_windows_refuses_is_logged_with_the_path_and_the_windows_error(tmp_path, monkeypatch, caplog):
    class Denied(OSError):
        winerror = 5

    def refuse(*a, **k):
        raise Denied(5, "Access is denied")

    monkeypatch.setattr(um, "is_elevated", lambda: False)
    monkeypatch.setattr(um.subprocess, "Popen", refuse)
    logger = logging.getLogger("PlanningUpdater")
    logger.propagate = True
    with caplog.at_level(logging.ERROR, logger="PlanningUpdater"):
        assert um.launch_and_check(tmp_path / "Planning.exe", tmp_path, tmp_path / "ok", logger) is False
    assert any(str(tmp_path / "Planning.exe") in r.getMessage() and "Windows error 5: Access is denied" in r.getMessage() for r in caplog.records)


# ------------------------------------------------------------------ the marker written by Planning
def test_planning_writes_the_marker_named_in_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(HEALTH_ENV, str(tmp_path / "x" / "ok"))
    assert write_update_health_marker(tmp_path / "none.txt") == tmp_path / "x" / "ok" and (tmp_path / "x" / "ok").read_text().startswith("Planning startup")


def test_planning_started_by_the_shell_finds_the_marker_in_the_request_file_and_removes_it(tmp_path):
    request = tmp_path / "request.txt"
    request.write_text(str(tmp_path / "y" / "ok"))
    assert write_update_health_marker(request) == tmp_path / "y" / "ok" and (tmp_path / "y" / "ok").is_file() and not request.exists()


def test_no_update_waiting_means_no_marker(tmp_path):
    assert write_update_health_marker(tmp_path / "nothing.txt") is None
    (tmp_path / "empty.txt").write_text("")
    assert write_update_health_marker(tmp_path / "empty.txt") is None


def test_updater_and_planning_use_the_same_data_folder_and_request_file_name():
    from utility.health import HEALTH_REQUEST
    assert HEALTH_REQUEST.name == um.HEALTH_REQUEST_NAME


def test_the_marker_is_written_when_the_pages_are_built_not_before(monkeypatch, tmp_path):
    source = (Path(__file__).resolve().parent.parent / "gui" / "gui.py").read_text(encoding="utf-8")
    assert source.index("Planning started: all pages built") < source.index("write_update_health_marker()")
    assert "write_update_health_marker" not in (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
    assert "PLANNING_UPDATE_HEALTH_FILE" not in (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")


# ------------------------------------------------------------------ what the user is told
@pytest.mark.parametrize("state, expected", [("restored", "still in use and nothing was lost"), ("untouched", "still in use and nothing was lost"),
                                             ("incomplete", "could NOT be restored completely")])
def test_the_failure_note_text_depends_on_the_state(tmp_path, state, expected):
    path = tmp_path / "n.txt"
    path.write_text(f"version=2.0.0\nreason=copy failed\nstate={state}\nbackup=C:/Backup\nlog=C:/log.txt\n", encoding="utf-8")
    text = updater.consume_update_failure_notice(path)
    assert expected in text and "2.0.0" in text and "copy failed" in text and "C:/log.txt" in text
    assert ("C:/Backup" in text) == (state == "incomplete") and not path.exists()


def test_a_note_written_by_the_earlier_updater_without_a_state_is_still_shown(tmp_path):
    path = tmp_path / "n.txt"
    path.write_text("version=1.9.0\nreason=old note\n", encoding="utf-8")
    assert "was NOT installed" in updater.consume_update_failure_notice(path)


def test_a_start_failure_names_the_operation_the_file_and_the_windows_error(tmp_path, monkeypatch):
    class Denied(OSError):
        winerror = 5

    def refuse(*a, **k):
        raise Denied(5, "Access is denied")

    monkeypatch.setattr(updater.subprocess, "Popen", refuse)
    with pytest.raises(RuntimeError) as caught:
        updater._start_updater(tmp_path / "PlanningUpdater.exe", [], elevated=False)
    text = str(caught.value)
    assert "Starting the updater failed." in text and str(tmp_path / "PlanningUpdater.exe") in text and "Windows error 5: Access is denied" in text
    assert "Protection history" in text and "do not turn the protection off" in text.lower() and "disable" not in text.lower()


def test_the_security_hint_never_asks_for_protection_to_be_turned_off_or_for_exclusions():
    for hint in (um.SECURITY_EVENT_HINT, updater.SECURITY_EVENT_HINT):
        lowered = hint.lower()
        assert "do not turn the protection off" in lowered and "exclusion" not in lowered and "exception" not in lowered and "disable" not in lowered


# ---- the start of the new version under an antivirus scan, and a rollback that must not meet a running Planning
class _Proc:
    def __init__(self, polls=None):
        self.pid, self.returncode, self.events = 77, None, []
        self._polls = list(polls or [])

    def poll(self):
        if self._polls:
            self.returncode = self._polls.pop(0)
        return self.returncode

    def terminate(self):
        self.events.append("terminate")

    def wait(self, timeout=None):
        self.events.append("wait")

    def kill(self):
        self.events.append("kill")


def test_a_new_version_that_never_reports_is_stopped_and_awaited_before_the_rollback(tmp_path, monkeypatch):
    monkeypatch.setattr(um, "is_elevated", lambda: False)
    monkeypatch.setattr(um, "HEALTH_WAIT_SECONDS", 3)
    monkeypatch.setattr(um.time, "sleep", lambda _s: None)
    proc = _Proc()
    monkeypatch.setattr(um.subprocess, "Popen", lambda *a, **k: proc)
    assert um.launch_and_check(tmp_path / "Planning.exe", tmp_path, tmp_path / "ok", logging.getLogger("t")) is False
    assert proc.events == ["terminate", "wait"]                       # it is gone before anything is restored


def test_a_new_version_that_ignores_terminate_is_killed(tmp_path, monkeypatch):
    monkeypatch.setattr(um, "is_elevated", lambda: False)
    monkeypatch.setattr(um, "HEALTH_WAIT_SECONDS", 1)
    monkeypatch.setattr(um.time, "sleep", lambda _s: None)

    class Stubborn(_Proc):
        def wait(self, timeout=None):
            self.events.append("wait")
            if "kill" not in self.events:
                raise um.subprocess.TimeoutExpired("Planning.exe", timeout)

    proc = Stubborn()
    monkeypatch.setattr(um.subprocess, "Popen", lambda *a, **k: proc)
    assert um.launch_and_check(tmp_path / "Planning.exe", tmp_path, tmp_path / "ok", logging.getLogger("t")) is False
    assert proc.events == ["terminate", "wait", "kill", "wait"]


def test_a_start_that_crashes_at_once_is_repeated_and_can_still_succeed(tmp_path, monkeypatch):
    monkeypatch.setattr(um, "is_elevated", lambda: False)
    monkeypatch.setattr(um.time, "sleep", lambda _s: None)
    health = tmp_path / "ok"
    started = []

    def popen(*a, **k):
        started.append(1)
        if len(started) == 1:
            return _Proc(polls=[1])                                   # the first start dies (e.g. files locked by a scan)
        health.write_text("ok")                                       # the second one reaches its pages
        return _Proc()

    monkeypatch.setattr(um.subprocess, "Popen", popen)
    assert um.launch_and_check(tmp_path / "Planning.exe", tmp_path, health, logging.getLogger("t")) is True
    assert len(started) == 2


def test_a_start_that_keeps_crashing_stops_after_the_attempts(tmp_path, monkeypatch):
    monkeypatch.setattr(um, "is_elevated", lambda: False)
    monkeypatch.setattr(um.time, "sleep", lambda _s: None)
    started = []
    monkeypatch.setattr(um.subprocess, "Popen", lambda *a, **k: started.append(1) or _Proc(polls=[1]))
    assert um.launch_and_check(tmp_path / "Planning.exe", tmp_path, tmp_path / "ok", logging.getLogger("t")) is False
    assert len(started) == um.START_ATTEMPTS


def test_a_shell_started_planning_that_never_reports_is_ended_too(tmp_path, monkeypatch):
    monkeypatch.setattr(um, "is_elevated", lambda: True)
    monkeypatch.setattr(um, "HEALTH_WAIT_SECONDS", 2)
    monkeypatch.setattr(um.time, "sleep", lambda _s: None)
    monkeypatch.setattr(um.subprocess, "Popen", lambda *a, **k: None)
    stopped = []
    monkeypatch.setattr(um, "_stop_shell_started", lambda exe, log: stopped.append(exe.name))
    assert um.launch_and_check(tmp_path / "Planning.exe", tmp_path, tmp_path / "ok", logging.getLogger("t")) is False
    assert stopped == ["Planning.exe"]


def test_the_updater_is_started_without_the_users_python_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONHOME", "C:/Python312")
    monkeypatch.setenv("PYTHONPATH", "C:/libs")
    seen = {}
    monkeypatch.setattr(updater.subprocess, "Popen", lambda args, **kw: seen.update(kw))
    updater._start_updater(tmp_path / "PlanningUpdater.exe", [], elevated=False)
    assert "PYTHONHOME" not in seen["env"] and "PYTHONPATH" not in seen["env"] and seen["env"]["PYTHONNOUSERSITE"] == "1"


# ------------------------------------------------------------------ health marker location / administrator rights
def test_the_health_marker_is_in_the_users_planning_folder_not_in_the_owner_only_temp_stage(tmp_path):
    path = um.health_marker_path()
    assert path.parent == tmp_path / "local" / "Planning" / "update_health"
    assert str(os.getpid()) in path.name
    # the way Planning itself writes it: from the environment variable, as the normal user
    os.environ[HEALTH_ENV] = str(path)
    try:
        assert write_update_health_marker() == path and path.is_file()
    finally:
        os.environ.pop(HEALTH_ENV, None)
    um._remove_health_marker(path)
    assert not path.exists() and not path.parent.exists()                      # the file and its now-empty folder are removed


def test_a_run_waits_for_the_marker_outside_the_temp_stage_and_removes_it_afterwards(tmp_path, isolated, monkeypatch):
    install = make_install(tmp_path)
    seen = []

    def launch(exe, working_dir, health, logger):
        seen.append(health)
        health.parent.mkdir(parents=True, exist_ok=True)
        health.write_text("ok")                                                # Planning wrote its marker
        return True

    monkeypatch.setattr(um, "launch_and_check", launch)
    assert um.run(args_for(tmp_path, install, make_zip(tmp_path))) == 0
    assert seen[0] == um.health_marker_path()
    assert seen[0].parent.name == "update_health" and "PlanningUpdater_" not in str(seen[0])   # never under the mkdtemp() stage
    assert not seen[0].exists()


def test_the_updater_needs_administrator_rights_on_windows_only():
    assert um.must_refuse_without_admin("win32", False) is True
    assert um.must_refuse_without_admin("win32", True) is False
    assert um.must_refuse_without_admin("linux", False) is False               # the tests and CI on other systems are not blocked


def test_a_manual_start_of_the_updater_without_administrator_rights_changes_nothing(tmp_path, isolated, monkeypatch):
    import types
    install = make_install(tmp_path)
    before = tree(install)
    monkeypatch.setattr(um, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(um, "is_elevated", lambda: False)
    monkeypatch.setattr(um, "run", lambda args: pytest.fail("the update must not run without administrator rights"))
    monkeypatch.setattr(sys, "argv", ["PlanningUpdater.exe", "--zip", str(make_zip(tmp_path)), "--install-dir", str(install),
                                      "--backup-dir", str(tmp_path / "bk"), "--version", "2.0.0"])
    assert um.main() == 3
    assert tree(install) == before and "administrator rights" in isolated[0][1]


def test_every_update_asks_for_administrator_approval_even_when_the_install_folder_is_writable(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    install = tmp_path / "install"
    install.mkdir()
    (install / "PlanningUpdater.exe").write_bytes(b"updater-binary")
    archive = tmp_path / "planning.zip"
    archive.write_bytes(b"zip-bytes")
    assert updater._needs_elevation(install) is False                          # the folder IS writable without administrator rights
    captured = {}
    monkeypatch.setattr(updater, "_start_updater", lambda path, args, elevated: captured.update(elevated=elevated))
    launch = updater.install_update(archive, install, "1.4.9")
    try:
        assert captured["elevated"] is True and launch.elevated is True
    finally:
        import shutil
        shutil.rmtree(launch.stage_root, ignore_errors=True)
