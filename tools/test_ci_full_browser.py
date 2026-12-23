from scripts.ci_full_browser import all_files, shard_files, summarize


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
