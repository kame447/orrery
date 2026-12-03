from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.ci_bridge_shards import partition, verify


def test_partition_preserves_file_groups_and_every_node():
    nodes = [f"test_{i}.py::test_{j}" for i in range(6) for j in range(i+1)]
    shards = partition(nodes, 3)
    assert Counter(n for s in shards for n in s) == Counter(nodes)
    for i in range(6):
        assert sum(any(n.startswith(f"test_{i}.py::") for n in s) for s in shards) == 1
    assert [set(s) for s in partition(list(reversed(nodes)), 3)] == [set(s) for s in shards]


def test_real_pytest_shards_and_rejects_missing_evidence(tmp_path):
    root = Path(__file__).resolve().parents[1] / 'scripts'
    for i in range(3):
        (tmp_path / f"test_{i}.py").write_text(
            "import pytest\n"
            "@pytest.mark.parametrize('arg', [1, 2])\n"
            "def test_pass(arg): assert arg > 0\n"
            "@pytest.mark.skip(reason='fixture')\n"
            "def test_skip(): pass\n"
        )
    records=[]
    for i in range(3):
        path=tmp_path/f"bridge-shard-{i}.json"
        p=subprocess.run([sys.executable,"-m","pytest","-q","-p","ci_bridge_shards",
                          "--bridge-shard-index",str(i),"--bridge-shard-count","3",
                          "--bridge-shard-evidence",str(path)],
                         cwd=tmp_path,env={**os.environ,"PYTHONPATH":str(root)},
                         capture_output=True,text=True)
        assert p.returncode==0,p.stdout+p.stderr
        records.append(json.loads(path.read_text()))
    assert verify(records,3)["outcomes"]=={"passed":6,"skipped":3}
    records[0]["terminal"].pop()
    with pytest.raises(ValueError,match="missing or duplicate execution"):
        verify(records,3)
