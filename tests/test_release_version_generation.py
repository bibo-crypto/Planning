from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from set_release_version import apply_release_version

def _make_root(path: Path) -> Path:
    (path / "utility").mkdir()
    (path / "version.txt").write_text("1.0.0\n", encoding="ascii")
    (path / "utility" / "updater.py").write_text('DEFAULT_APP_VERSION = "1.0.0"\n', encoding="utf-8")
    (path / "installer.iss").write_text('#define AppVersion   "1.0.0"\n', encoding="utf-8")
    return path

def test_tag_generates_all_build_versions(tmp_path):
    root = _make_root(tmp_path)
    assert apply_release_version(root, "v2.7.13") == "2.7.13"
    assert (root / "version.txt").read_text(encoding="ascii") == "2.7.13\n"
    assert 'DEFAULT_APP_VERSION = "2.7.13"' in (root / "utility" / "updater.py").read_text(encoding="utf-8")
    assert '#define AppVersion   "2.7.13"' in (root / "installer.iss").read_text(encoding="utf-8")

@pytest.mark.parametrize("tag", ["1.2.3", "v1.2", "v1.2.3.4", "v01.2.3", "v1.2.-3"])
def test_invalid_tag_is_rejected_without_changes(tmp_path, tag):
    root = _make_root(tmp_path)
    with pytest.raises(ValueError):
        apply_release_version(root, tag)
    assert (root / "version.txt").read_text(encoding="ascii") == "1.0.0\n"
