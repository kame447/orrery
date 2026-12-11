from xml.etree import ElementTree

import pytest

from scripts.ci_reader_browser import TEST_NAMES, verify_report


CLASSNAME = "tests.test_reader_restore_bottom"


def write_report(path, names=TEST_NAMES, *, classname=CLASSNAME, outcome=None):
    suite = ElementTree.Element("testsuite")
    for name in names:
        ElementTree.SubElement(suite, "testcase", classname=classname, name=name)
    if outcome:
        ElementTree.SubElement(suite[-1], outcome)
    ElementTree.ElementTree(suite).write(path)


def test_reader_report_accepts_all_three_cases_in_any_order(tmp_path):
    report = tmp_path / "reader-browser.xml"
    write_report(report, reversed(TEST_NAMES))
    verify_report(report)


@pytest.mark.parametrize("names,classname", [
    ((), CLASSNAME),
    (TEST_NAMES[:-1], CLASSNAME),
    (TEST_NAMES[:-1] + (TEST_NAMES[0],), CLASSNAME),
    (TEST_NAMES[:-1] + ("unrelated_case",), CLASSNAME),
    (TEST_NAMES, "tests.unrelated_file"),
])
def test_reader_report_rejects_missing_or_unexpected_ids(tmp_path, names, classname):
    report = tmp_path / "reader-browser.xml"
    write_report(report, names, classname=classname)
    with pytest.raises(ValueError, match="Reader test IDs differ"):
        verify_report(report)


@pytest.mark.parametrize("outcome", ["skipped", "failure", "error"])
def test_reader_report_requires_success_for_every_case(tmp_path, outcome):
    report = tmp_path / "reader-browser.xml"
    write_report(report, outcome=outcome)
    with pytest.raises(ValueError, match=f"reported {outcome}"):
        verify_report(report)


def test_reader_report_rejects_missing_or_invalid_xml(tmp_path):
    report = tmp_path / "reader-browser.xml"
    with pytest.raises(FileNotFoundError):
        verify_report(report)
    report.write_text("<testsuite>")
    with pytest.raises(ElementTree.ParseError):
        verify_report(report)
