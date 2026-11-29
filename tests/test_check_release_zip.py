"""Regression tests for release ZIP structure validation."""
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import check_release_zip as tool  # noqa: E402


@pytest.fixture(autouse=True)
def small_is_fine(monkeypatch):
    monkeypatch.setattr(tool, "MIN_PLAUSIBLE_BYTES", 0)


def make(tmp_path, entries, name="release.zip"):
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as archive:
        for entry, content in entries.items():
            archive.writestr(entry, content)
    return path


GOOD = {
    "Planning.exe": b"exe",
    "version.txt": b"1.3.6\n",
    "_internal/python314.dll": b"dll",
    "_internal/base_library.zip": b"x",
}


def test_a_complete_package_is_accepted(tmp_path):
    assert tool.check_zip(make(tmp_path, GOOD)) == []


def test_embedded_version_is_ignored(tmp_path):
    # A stale embedded marker must not influence acceptance; the updater
    # overwrites it with the GitHub release tag after copying the package.
    stale = dict(GOOD)
    stale["version.txt"] = b"0.0.1\\n"
    assert tool.check_zip(make(tmp_path, stale)) == []


def test_package_without_version_txt_is_accepted(tmp_path):
    package = {key: value for key, value in GOOD.items() if key != "version.txt"}
    assert tool.check_zip(make(tmp_path, package)) == []


def test_the_exe_only_release_zip_is_refused(tmp_path):
    problems = tool.check_zip(make(tmp_path, {"Planning.exe": b"x" * 100}))
    assert any("python3*.dll is missing" in problem and "build.bat" in problem for problem in problems)
    assert len(problems) >= 1


def test_a_package_without_base_library_is_refused(tmp_path):
    incomplete = {"Planning.exe": b"exe", "_internal/python314.dll": b"dll"}
    problems = tool.check_zip(make(tmp_path, incomplete))
    assert any("base_library.zip" in problem for problem in problems)


def test_a_package_inside_one_top_folder_is_accepted(tmp_path):
    assert tool.check_zip(make(tmp_path, {f"Planning/{key}": value for key, value in GOOD.items()})) == []


def test_no_exe_and_not_a_zip_are_reported(tmp_path):
    assert any("Planning.exe is not at the top" in problem for problem in tool.check_zip(make(tmp_path, {"readme.txt": b"x"})))
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    assert any("not a readable ZIP" in problem for problem in tool.check_zip(broken))


def test_a_zip_far_too_small_for_a_whole_program_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "MIN_PLAUSIBLE_BYTES", 10**9)
    assert any("unpacks to only" in problem for problem in tool.check_zip(make(tmp_path, GOOD)))


def test_main_returns_the_exit_code(tmp_path, capsys):
    assert tool.main([str(make(tmp_path, GOOD))]) == 0
    assert tool.main([str(make(tmp_path, {"Planning.exe": b"x"}, "bad.zip"))]) == 1
    assert "REFUSE" in capsys.readouterr().out
