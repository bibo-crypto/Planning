"""The release tag, not the ZIP's embedded marker, owns installed version state."""
from __future__ import annotations

import zipfile
from argparse import Namespace
from pathlib import Path

import updater_main


def test_successful_update_overwrites_any_packaged_version_with_release_tag(tmp_path, monkeypatch):
    install = tmp_path / "installed"
    install.mkdir()
    (install / "Planning.exe").write_bytes(b"old executable")
    (install / "version.txt").write_text("1.3.11\n", encoding="ascii")

    package = tmp_path / "package"
    (package / "_internal").mkdir(parents=True)
    (package / "Planning.exe").write_bytes(b"new executable")
    (package / "_internal" / "python312.dll").write_bytes(b"python dll")
    (package / "_internal" / "base_library.zip").write_bytes(b"stdlib")
    (package / "PlanningUpdater.exe").write_bytes(b"updater")        # a package must carry the updater for the NEXT update
    # Deliberately stale: the updater must not trust this value.
    (package / "version.txt").write_text("0.0.1\n", encoding="ascii")

    archive = tmp_path / "planning.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
        for item in package.rglob("*"):
            if item.is_file():
                output.write(item, item.relative_to(package).as_posix())

    monkeypatch.setattr(updater_main, "launch_and_check", lambda *args, **kwargs: True)
    args = Namespace(
        zip=str(archive),
        install_dir=str(install),
        backup_dir=str(tmp_path / "backup"),
        version="v1.4.2",
        parent_pid=0,
        log=str(tmp_path / "updater.log"),
        started_marker=None,
    )

    assert updater_main.run(args) == 0
    assert (install / "Planning.exe").read_bytes() == b"new executable"
    assert (install / "version.txt").read_text(encoding="ascii").strip() == "1.4.2"
