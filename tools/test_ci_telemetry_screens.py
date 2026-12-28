from xml.etree import ElementTree

import pytest

from scripts.ci_telemetry_screens import CASES, FILES, verify_report


def write_report(path, cases, outcome=None):
    suite = ElementTree.Element("testsuite")
    for number, (classname, name) in enumerate(cases):
        case = ElementTree.SubElement(suite, "testcase", classname=classname, name=name)
        if outcome and number == 1:
            ElementTree.SubElement(case, outcome)
    ElementTree.ElementTree(suite).write(path)


def test_report_accepts_every_listed_case_once(tmp_path):
    report = tmp_path / "report.xml"
    write_report(report, CASES)
    assert verify_report(report) == len(CASES) == len(set(CASES)) == 40
    pointer = "tests.test_mini_telemetry_pointer"
    assert (pointer, "test_waiting_badges_follow_a_drag_and_leave_when_answered") in CASES
    assert (pointer, "test_mail_only_agent_click[dot-muse-True-graph]") in CASES
    assert (pointer, "test_narrow_mail_only_without_peers[muse-False]") in CASES
    assert (pointer, "test_faded_portraits_do_not_show_the_initials_beneath_them") not in CASES
    assert {classname.split(".")[-1] + ".py" for classname, _ in CASES} == {f.split("/")[-1] for f in FILES}


@pytest.mark.parametrize("cases", [
    [], CASES[1:], CASES[1:] + CASES[1:2], CASES + CASES[:1],
], ids=["empty", "missing", "replaced-by-repeat", "repeated"])
def test_report_rejects_a_different_set_of_cases(tmp_path, cases):
    report = tmp_path / "report.xml"
    write_report(report, cases)
    with pytest.raises(ValueError, match="differ from the list"):
        verify_report(report)


@pytest.mark.parametrize("outcome", ["skipped", "failure", "error"])
def test_report_rejects_a_case_that_did_not_pass(tmp_path, outcome):
    report = tmp_path / "report.xml"
    write_report(report, CASES, outcome)
    with pytest.raises(ValueError, match=outcome):
        verify_report(report)
