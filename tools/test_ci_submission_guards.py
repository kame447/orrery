from xml.etree import ElementTree

import pytest

from scripts.ci_submission_guards import verify_report


def write_report(path, outcomes):
    suite = ElementTree.Element("testsuite")
    for number, outcome in enumerate(outcomes):
        case = ElementTree.SubElement(suite, "testcase", classname="tests.guards", name=str(number))
        if outcome:
            ElementTree.SubElement(case, outcome)
    ElementTree.ElementTree(suite).write(path)


def test_report_accepts_only_passed_cases(tmp_path):
    report = tmp_path / "report.xml"
    write_report(report, [None, None])
    assert verify_report(report) == 2


@pytest.mark.parametrize("outcomes", [
    [], [None, "skipped"], [None, "failure"], ["error", None],
])
def test_report_rejects_an_unchecked_or_failed_case(tmp_path, outcomes):
    report = tmp_path / "report.xml"
    write_report(report, outcomes)
    with pytest.raises(ValueError):
        verify_report(report)
