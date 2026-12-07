"""Write a resilient, human-readable CI summary from pytest output.

The pytest process can be killed by GitHub Actions when a Windows job is cancelled or
hits its timeout.  In that case JUnit XML is commonly missing, empty, or truncated.
This module deliberately reports that situation as INTERRUPTED instead of treating
an absent result as a green run.
"""
from __future__ import annotations

import argparse
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path


_INTERRUPTED_STATUSES = {"cancelled", "canceled", "timed_out", "timeout", "interrupted"}
_SUMMARY_RE = re.compile(r"(?P<summary>\d+\s+(?:passed|failed|skipped|error|errors|xfailed|xpassed|deselected|warnings?)(?:,\s*\d+\s+(?:passed|failed|skipped|error|errors|xfailed|xpassed|deselected|warnings?))*\s+in\s+[\d.]+s.*)")
_COUNT_RE = re.compile(r"(\d+)\s+(passed|failed|skipped|errors?|xfailed|xpassed|deselected|warnings?)")


class JUnitResult:
    __slots__ = ("valid", "reason", "tests", "failures", "errors", "skipped", "failed_names")

    def __init__(self, valid: bool, reason: str, tests: int = 0, failures: int = 0,
                 errors: int = 0, skipped: int = 0, failed_names: tuple[str, ...] = ()):
        self.valid = valid
        self.reason = reason
        self.tests = tests
        self.failures = failures
        self.errors = errors
        self.skipped = skipped
        self.failed_names = failed_names


def _int_attr(element: ET.Element, name: str) -> int:
    try:
        return max(0, int(element.attrib.get(name, 0)))
    except (TypeError, ValueError):
        return 0


def read_junit(path: Path) -> JUnitResult:
    """Read JUnit XML without allowing filesystem or parser errors to escape."""
    if not path.is_file():
        return JUnitResult(False, "missing")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return JUnitResult(False, f"unreadable: {exc}")
    if not raw.strip():
        return JUnitResult(False, "empty")
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError) as exc:
        return JUnitResult(False, f"malformed: {exc}")

    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    if root.tag != "testsuites" and not suites:
        return JUnitResult(False, "no testsuite element")
    failed_names: list[str] = []
    tests = failures = errors = skipped = 0
    for suite in suites:
        tests += _int_attr(suite, "tests")
        failures += _int_attr(suite, "failures")
        errors += _int_attr(suite, "errors")
        skipped += _int_attr(suite, "skipped")
        for case in suite.iter("testcase"):
            if case.find("failure") is not None or case.find("error") is not None:
                failed_names.append(f"{case.attrib.get('classname', '')}::{case.attrib.get('name', '')}")
    return JUnitResult(True, "ok", tests, failures, errors, skipped, tuple(failed_names))


def _read_log(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _log_counts(log: str) -> tuple[str, dict[str, int]]:
    summary = ""
    for line in reversed(log.replace("\r", "").splitlines()):
        match = _SUMMARY_RE.search(line)
        if match:
            summary = match.group("summary").strip("= ").strip()
            break
    counts: dict[str, int] = {}
    for number, word in _COUNT_RE.findall(summary):
        key = "error" if word.startswith("error") else "warning" if word.startswith("warning") else word.rstrip("s")
        counts[key] = int(number)
    return summary, counts


def _is_interrupted(job_status: str | None, explicit: bool = False) -> bool:
    return explicit or (job_status or "").strip().lower() in _INTERRUPTED_STATUSES


def build_report(xml: Path, log: Path, *, job_status: str = "", interrupted: bool = False) -> tuple[str, dict]:
    """Return Markdown and structured data for one pytest invocation."""
    junit = read_junit(xml)
    log_text = _read_log(log)
    summary, log_counts = _log_counts(log_text)
    was_interrupted = _is_interrupted(job_status, interrupted)
    if was_interrupted:
        status = "INTERRUPTED"
    elif not junit.valid:
        status = "FAIL"
    elif junit.failures or junit.errors or (job_status or "").lower() == "failure":
        status = "FAIL"
    else:
        status = "PASS"

    tests = junit.tests if junit.valid else sum(log_counts.get(k, 0) for k in ("passed", "failed", "error", "skipped"))
    failures = junit.failures if junit.valid else log_counts.get("failed", 0)
    errors = junit.errors if junit.valid else log_counts.get("error", 0)
    skipped = junit.skipped if junit.valid else log_counts.get("skipped", 0)
    passed = max(0, tests - failures - errors - skipped)
    failed_names = list(junit.failed_names)
    if not failed_names and status == "INTERRUPTED":
        failed_names = ["pytest execution did not finish"]

    lines = [
        f"# Pytest report — **{status}**", "",
        f"- Tests: **{tests}**", f"- Passed: **{passed}**",
        f"- Failed: **{failures}**", f"- Skipped: **{skipped}**", f"- Errors: **{errors}**",
    ]
    if summary:
        lines += [f"- Pytest summary: `{summary}`"]
    if not junit.valid:
        lines += [f"- JUnit XML: **unavailable ({junit.reason})**"]
    lines += ["", "## Failed tests"]
    lines += [f"- `{name}`" for name in failed_names] or ["- None"]
    lines += ["", "## Full log", "", f"See `{log.name}` in the uploaded artifact.", ""]
    data = {
        "status": status,
        "junit": {"valid": junit.valid, "reason": junit.reason, "tests": tests,
                  "failures": failures, "errors": errors, "skipped": skipped},
        "summary": summary,
        "failed_names": failed_names,
        "log": log.name,
    }
    return "\n".join(lines), data


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--xml", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--job-status", default=os.environ.get("CI_JOB_STATUS", ""))
    parser.add_argument("--interrupted", action="store_true")
    args = parser.parse_args()
    markdown, _ = build_report(args.xml, args.log, job_status=args.job_status, interrupted=args.interrupted)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(markdown, encoding="utf-8")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        Path(summary_path).write_text(markdown + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
