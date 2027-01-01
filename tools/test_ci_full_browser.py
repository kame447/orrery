from scripts.ci_full_browser import SCREEN_ROOT_FILES, all_files, file_env, shard_files, summarize


def test_only_the_listed_files_see_the_screen_telemetry_as_their_checkout():
    base = {"ORRERY_SCREEN_TELEMETRY": "/screens", "ORRERY_TEST_TELEMETRY_ROOT": "/contract"}
    assert set(SCREEN_ROOT_FILES) <= set(all_files())
    env = file_env(SCREEN_ROOT_FILES[0], base)
    assert env["ORRERY_TEST_TELEMETRY_ROOT"] == env["ORRERY_TELEMETRY_ROOT"] == "/screens"
    assert env["PYTHONPATH"].startswith("/screens/tests")
    assert file_env("tests/test_reader_panel.py", base) == base


def test_the_two_files_that_need_more_than_the_shard_environment_get_it():
    base = {"TMPDIR": "/home/runner/work/_temp", "ORRERY_TEST_TELEMETRY_ROOT": "/contract"}
    assert file_env("tests/test_runtime_target.py", base)["TMPDIR"] == "/tmp"
    env = file_env("tests/test_mobile_input.py", base)
    assert env["PYTHONPATH"].split(":") == ["/contract", "/contract/packages/agentstack_mail/src"]
    assert env["TMPDIR"] == base["TMPDIR"]


def test_shards_cover_every_file_once():
    files = all_files()
    assert files
    assert sorted(f for shard in range(8) for f in shard_files(files, shard, 8)) == sorted(files)


def test_summary_counts_cases_and_names_missing_reports(tmp_path):
    (tmp_path / "test_a.xml").write_text(
        '<testsuite><testcase classname="tests.test_a" name="ok" time="60"/>'
        '<testcase classname="tests.test_a" name="bad" time="0"><failure/></testcase>'
        '<testcase classname="tests.test_a" name="no" time="0"><skipped/></testcase></testsuite>'
    )
    text = summarize(tmp_path, ["tests/test_a.py", "tests/test_b.py"])
    assert text.startswith("files 1/2, passed 1, failed 1, skipped 1, test time 1.0 min\n")
    assert "- no report: tests/test_b.py" in text and "- failed: tests.test_a::bad" in text


def test_summary_does_not_count_empty_reports_as_covered_files(tmp_path):
    (tmp_path / "test_empty.xml").write_text('<testsuites><testsuite tests="0"/></testsuites>')
    (tmp_path / "test_skip.xml").write_text(
        '<testsuite><testcase classname="tests.test_skip" name="no"><skipped/></testcase></testsuite>'
    )
    text = summarize(tmp_path, ["tests/test_empty.py", "tests/test_skip.py", "tests/test_missing.py"])
    assert text.startswith("files 1/3, passed 0, failed 0, skipped 1, test time 0.0 min\n")
    assert "- empty report (no test cases): tests/test_empty.py" in text
    assert "- no report: tests/test_missing.py" in text
