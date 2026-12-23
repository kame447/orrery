"""screen_record.js keeps counts for a black screen: bounded, on this machine, and without content."""
import json
from pathlib import Path

from test_conversation_review_regressions import cockpit, open_agents_fixture

SCRIPT = (Path(__file__).resolve().parents[1] / "screen_record.js").read_text()
FIELDS = {"at", "why", "elements", "layered", "rows", "skipped", "mailRows", "width", "height", "scale",
          "hidden", "error"}


def test_screen_record_sends_nothing():
    for name in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "postMessage"):
        assert name not in SCRIPT


def test_screen_record_is_bounded_and_holds_no_content(cockpit):
    js, _wait = open_agents_fixture(cockpit, {"Example": "codex"})
    js("""document.dispatchEvent(new CustomEvent('oc:mail',{detail:{messages:[{id:1,ts:1700000000,
        sender:'SecretSender',recipients:[{name:'SecretTo',kind:'to'}],subject:'SecretSubject /secret/path',
        excerpt:'SecretText'}]}}));
      const error=new TypeError('SecretText /secret/path');
      dispatchEvent(new ErrorEvent('error',{error,message:error.message,filename:'/secret/path.js'}));
      OrreryScreenRecord.record('oldest');
      for(let i=0;i<300;i++)OrreryScreenRecord.record('timer');
      OrreryScreenRecord.record('newest')""")
    raw = js("localStorage.getItem('orrery.screen-record.v1')")
    entries = json.loads(raw)
    assert len(entries) == 120
    # The oldest entries go first, and the whole record stays small.
    assert entries[-1]["why"] == "newest" and all(entry["why"] != "oldest" for entry in entries)
    assert len(raw) < 40_000
    assert set(entries[-1]) == FIELDS
    assert entries[-1]["error"]["kind"] == "TypeError" and set(entries[-1]["error"]) == {"kind", "at"}
    assert entries[-1]["elements"] > 100 and 0 < entries[-1]["layered"] <= entries[-1]["elements"]
    assert entries[-1]["mailRows"] >= 1
    assert "Secret" not in raw and "secret" not in raw
