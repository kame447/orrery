from xml.etree import ElementTree

import pytest

from scripts.ci_submission_guards import CASES, CLASSNAME, verify_report


def write_report(path, names, outcome=None):
    suite = ElementTree.Element("testsuite")
    for number, name in enumerate(names):
        case = ElementTree.SubElement(suite, "testcase", classname=CLASSNAME, name=name)
        if outcome and number == 1:
            ElementTree.SubElement(case, outcome)
    ElementTree.ElementTree(suite).write(path)


def test_report_accepts_every_listed_case_once(tmp_path):
    report = tmp_path / "report.xml"
    write_report(report, CASES)
    assert verify_report(report) == len(CASES) == len(set(CASES))
    assert "test_hermes_rechecks_before_retrying_an_unsent_key[different-pane]" in CASES


@pytest.mark.parametrize("names", [
    [], CASES[1:], CASES[1:] + CASES[1:2], CASES + CASES[:1], CASES[1:] + ["test_new"],
], ids=["empty", "missing", "replaced-by-repeat", "repeated", "renamed"])
def test_report_rejects_a_different_set_of_cases(tmp_path, names):
    report = tmp_path / "report.xml"
    write_report(report, names)
    with pytest.raises(ValueError, match="differ from the list"):
        verify_report(report)


@pytest.mark.parametrize("outcome", ["skipped", "failure", "error"])
def test_report_rejects_a_case_that_did_not_pass(tmp_path, outcome):
    report = tmp_path / "report.xml"
    write_report(report, CASES, outcome)
    with pytest.raises(ValueError, match=outcome):
        verify_report(report)
