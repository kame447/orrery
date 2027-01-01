from pathlib import Path
from xml.etree import ElementTree

import pytest

from scripts.ci_reader_browser import (
    SHARD_COUNT, SHARD_ONE_FILES, TEST_IDS, merge_reports, shard_ids, verify_report,
)


CASES = tuple(
    (f"tests.{Path(filename).stem}", name)
    for filename, name in (node_id.split("::") for node_id in TEST_IDS)
)


def write_report(path, cases=CASES, *, outcome=None):
    suite = ElementTree.Element("testsuite")
    for classname, name in cases:
        ElementTree.SubElement(suite, "testcase", classname=classname, name=name)
    if outcome:
        ElementTree.SubElement(suite[-1], outcome)
    ElementTree.ElementTree(suite).write(path)


def test_reader_report_accepts_all_required_cases_in_any_order(tmp_path):
    assert len(set(CASES)) == len(CASES) == 105
    assert len({classname for classname, _ in CASES}) == 39
    # The missing-ID and outcome controls below exercise the newly required last case.
    assert CASES[-1] == ("tests.test_conversation_markdown", "test_intelligent_ui_claude_recovery_requires_explicit_completeness")
    report = tmp_path / "reader-browser.xml"
    write_report(report, reversed(CASES))
    verify_report(report)


@pytest.mark.parametrize("cases", [
    (),
    CASES[:-1],
    tuple(case for case in CASES if case[1] != "test_old_wheel_does_not_suppress_a_later_reading_restore"),
    (*CASES[:-1], CASES[0]),
    (*CASES[:-1], (CASES[-1][0], "unrelated_case")),
    (*CASES[:-1], ("tests.unrelated_file", CASES[-1][1])),
    tuple((classname, name.replace("[codex]", "[claude]")) for classname, name in CASES),
])
def test_reader_report_rejects_missing_or_unexpected_ids(tmp_path, cases):
    report = tmp_path / "reader-browser.xml"
    write_report(report, cases)
    with pytest.raises(ValueError, match="Required browser test IDs differ"):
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


def cases_of(ids):
    return [(f"tests.{Path(filename).stem}", name) for filename, name in (node_id.split("::") for node_id in ids)]


def write_shards(directory, shards):
    for shard, cases in shards.items():
        folder = directory / f"reader-browser-report-{shard}"
        folder.mkdir(parents=True)
        write_report(folder / f"reader-browser-{shard}.xml", cases)


def test_shards_split_every_required_case_exactly_once():
    shards = [shard_ids(shard) for shard in range(SHARD_COUNT)]
    assert all(shards)
    assert sorted(node for ids in shards for node in ids) == sorted(TEST_IDS)
    assert set(SHARD_ONE_FILES) == {node.split("::")[0] for node in shards[1]}
    with pytest.raises(ValueError):
        shard_ids(SHARD_COUNT)


def test_merged_shard_reports_cover_the_whole_set(tmp_path):
    write_shards(tmp_path, {shard: cases_of(shard_ids(shard)) for shard in range(SHARD_COUNT)})
    merge_reports(tmp_path, tmp_path / "out" / "reader-browser.xml")
    verify_report(tmp_path / "out" / "reader-browser.xml")


@pytest.mark.parametrize("shards", [
    {0: cases_of(shard_ids(0))},
    {1: cases_of(shard_ids(1))},
    {},
    {0: cases_of(shard_ids(0)), 1: cases_of(shard_ids(1))[:-1]},
    {0: cases_of(shard_ids(0)), 1: cases_of(shard_ids(1)) + cases_of(shard_ids(0))[:1]},
    {0: cases_of(shard_ids(0)), 1: []},
])
def test_merge_rejects_a_missing_shard_or_an_incomplete_set(tmp_path, shards):
    write_shards(tmp_path, shards)
    with pytest.raises(ValueError):
        merge_reports(tmp_path, tmp_path / "out" / "reader-browser.xml")


@pytest.mark.parametrize("outcome", ["skipped", "failure", "error"])
def test_merge_rejects_a_bad_outcome_in_either_shard(tmp_path, outcome):
    write_shards(tmp_path, {0: cases_of(shard_ids(0))})
    folder = tmp_path / "reader-browser-report-1"
    folder.mkdir()
    write_report(folder / "reader-browser-1.xml", cases_of(shard_ids(1)), outcome=outcome)
    with pytest.raises(ValueError):
        merge_reports(tmp_path, tmp_path / "out" / "reader-browser.xml")
