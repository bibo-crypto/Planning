"""Validate that a release ZIP contains the complete Planning application.

The embedded version.txt is deliberately NOT checked. The updater's authoritative
version is the GitHub release tag, which is written to the installed version.txt
after the package has been copied successfully.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

MIN_PLAUSIBLE_BYTES = 40 * 1024 * 1024


def check_zip(path: Path) -> list[str]:
    """Return package-structure problems; an empty list means the ZIP is complete."""
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        return [f"not a readable ZIP file: {exc}"]
    with archive:
        names = [n for n in archive.namelist() if not n.endswith("/")]
        lowered = {PurePosixPath(n.replace("\\\\", "/")).as_posix().lower(): n for n in names}
        exe_entries = [
            low for low in lowered
            if low == "planning.exe" or (low.count("/") == 1 and low.endswith("/planning.exe"))
        ]
        if not exe_entries:
            return ["Planning.exe is not at the top of the ZIP (the ZIP must hold the CONTENTS of dist\\Planning)"]
        prefix = exe_entries[0][:-len("planning.exe")]
        problems = []
        if archive.getinfo(lowered[exe_entries[0]]).file_size == 0:
            problems.append("Planning.exe is empty")
        dlls = [
            low for low in lowered
            if low.startswith(prefix + "_internal/")
            and PurePosixPath(low).name.startswith("python3")
            and low.endswith(".dll")
            and low.count("/") == prefix.count("/") + 1
        ]
        if not dlls:
            problems.append(
                "_internal\\python3*.dll is missing: the ZIP holds only %d file(s) (%s), "
                "but the whole program folder is needed - create it with \"build.bat\""
                % (len(names), ", ".join(PurePosixPath(n).name for n in names[:3]))
            )
        if prefix + "_internal/base_library.zip" not in lowered:
            problems.append("_internal\\base_library.zip is missing: the embedded Python standard library is incomplete")
        total = sum(item.file_size for item in archive.infolist())
        if total < MIN_PLAUSIBLE_BYTES:
            problems.append(f"the ZIP unpacks to only {total / 1024 / 1024:.1f} MB; a complete program folder is much bigger")
        return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\\n")[0])
    parser.add_argument("source", help="a ZIP file, or the https URL of the release asset")
    args = parser.parse_args(argv)
    path = Path(args.source)
    temp = None
    if args.source.lower().startswith(("http://", "https://")):
        temp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        temp.close()
        print(f"Downloading {args.source} ...")
        urllib.request.urlretrieve(args.source, temp.name)  # noqa: S310 -- owner supplies the release URL
        path = Path(temp.name)
    try:
        problems = check_zip(path)
    finally:
        if temp is not None:
            Path(temp.name).unlink(missing_ok=True)
    if problems:
        print("The updater will REFUSE this ZIP:")
        for problem in problems:
            print("  -", problem)
        return 1
    print("OK: the complete ZIP structure is valid. Installed version will come from the release tag.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
