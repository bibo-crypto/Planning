"""Generate release build versions from the Git tag."""
from __future__ import annotations
import argparse
import re
from pathlib import Path

TAG_PATTERN = re.compile(r"^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
ROOT = Path(__file__).resolve().parent.parent

def apply_release_version(root: Path, tag: str) -> str:
    match = TAG_PATTERN.fullmatch(str(tag).strip())
    if not match:
        raise ValueError(f"Invalid release tag {tag!r}; expected vMAJOR.MINOR.PATCH")
    version = ".".join(match.groups())
    updater_path = root / "utility" / "updater.py"
    installer_path = root / "installer.iss"
    updater, count_updater = re.subn(r'(?m)^DEFAULT_APP_VERSION = "[^"]+"$', f'DEFAULT_APP_VERSION = "{version}"', updater_path.read_text(encoding="utf-8"))
    installer, count_installer = re.subn(r'(?m)^(#define\s+AppVersion\s+)"[^"]+"$', rf'\g<1>"{version}"', installer_path.read_text(encoding="utf-8"))
    if count_updater != 1 or count_installer != 1:
        raise RuntimeError(f"Expected one version definition in each file; found {count_updater} and {count_installer}")
    (root / "version.txt").write_text(version + "\n", encoding="ascii", newline="\n")
    updater_path.write_text(updater, encoding="utf-8", newline="\n")
    installer_path.write_text(installer, encoding="utf-8", newline="\n")
    print(f"Release version generated from {tag}: {version}")
    return version

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag", help="Release tag, e.g. v1.4.1")
    args = parser.parse_args()
    try:
        apply_release_version(ROOT, args.tag)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
