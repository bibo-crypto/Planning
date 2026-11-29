"""The Git release tag generates all build-time version metadata."""
import re
from pathlib import Path
from utility import updater

ROOT = Path(__file__).resolve().parent.parent

def _version():
    return (ROOT / "version.txt").read_text(encoding="utf-8").strip().lstrip("vV")

def test_the_fallback_version_and_the_installer_agree_with_version_txt():
    expected = _version()
    assert updater.DEFAULT_APP_VERSION == expected
    installer = (ROOT / "installer.iss").read_text(encoding="utf-8")
    assert re.search(r'#define\s+AppVersion\s+"%s"' % re.escape(expected), installer)

def test_the_running_version_is_the_one_in_version_txt():
    expected = _version()
    assert updater.get_installed_version() == expected
    assert updater.APP_VERSION == expected
