"""Tests for the resilient CI pytest report generator."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("write_pytest_report", ROOT / "ci" / "write_pytest_report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


VALID = """<?xml version='1.0'?><testsuites tests='2' failures='1' errors='0' skipped='0'><testsuite tests='2' failures='1' errors='0' skipped='0'><testcase classname='t' name='ok'/><testcase classname='t' name='bad'><failure>boom</failure></testcase></testsuite></testsuites>"""


def files(tmp_path, xml=None, log="2 passed in 0.10s\n"):
    xml_path = tmp_path / "junit.xml"
    log_path = tmp_path / "pytest.log"
    if xml is not None:
        xml_path.write_text(xml, encoding="utf-8")
    log_path.write_text(log, encoding="utf-8")
    return xml_path, log_path


def test_valid_xml_reports_counts_and_failures(tmp_path):
    xml, log = files(tmp_path, VALID)
    markdown, data = report.build_report(xml, log, job_status="success")
    assert data["status"] == "FAIL"
    assert data["junit"]["tests"] == 2
    assert "t::bad" in markdown


def test_missing_xml_is_not_pass(tmp_path):
    xml, log = files(tmp_path)
    markdown, data = report.build_report(xml, log, job_status="failure")
    assert data["status"] == "FAIL"
    assert "unavailable (missing)" in markdown


def test_empty_xml_is_not_pass(tmp_path):
    xml, log = files(tmp_path, "")
    markdown, data = report.build_report(xml, log, job_status="failure")
    assert data["status"] == "FAIL"
    assert "unavailable (empty)" in markdown


def test_malformed_xml_is_not_pass(tmp_path):
    xml, log = files(tmp_path, "<testsuite>")
    markdown, data = report.build_report(xml, log, job_status="failure")
    assert data["status"] == "FAIL"
    assert "unavailable (malformed:" in markdown


def test_cancelled_execution_is_interrupted_even_without_xml(tmp_path):
    xml, log = files(tmp_path, "", log="....\n")
    markdown, data = report.build_report(xml, log, job_status="cancelled")
    assert data["status"] == "INTERRUPTED"
    assert "**INTERRUPTED**" in markdown
    assert "pytest execution did not finish" in markdown


def test_explicit_interrupted_execution_does_not_become_pass_from_partial_xml(tmp_path):
    xml, log = files(tmp_path, VALID, log="....\n")
    _, data = report.build_report(xml, log, interrupted=True)
    assert data["status"] == "INTERRUPTED"
