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
      OrreryScreenRecord.record('timer')""")
    raw = js("localStorage.getItem('orrery.screen-record.v1')")
    entries = json.loads(raw)
    assert set(entries[-1]) == FIELDS
    assert entries[-1]["error"]["kind"] == "TypeError" and set(entries[-1]["error"]) == {"kind", "at"}
    assert entries[-1]["elements"] > 100 and 0 < entries[-1]["layered"] <= entries[-1]["elements"]
    assert entries[-1]["mailRows"] >= 1
    assert "Secret" not in raw and "secret" not in raw


def test_screen_record_reads_no_style_of_what_is_not_drawn(cockpit):
    js, _wait = open_agents_fixture(cockpit, {"Example": "codex"})
    read = js("""(()=>{
      const box=document.createElement('div');
      box.innerHTML='<div class="closed" hidden></div><div class="far" style="content-visibility:auto;margin-top:99999px"></div>';
      for(const part of box.children)part.innerHTML='<p style="position:relative">x</p>'.repeat(3000);
      document.body.append(box);
      return new Promise(done=>requestAnimationFrame(()=>setTimeout(()=>{
        const style=getComputedStyle,seen={closed:0,far:0,drawn:0};
        window.getComputedStyle=(element,...rest)=>{
          seen[element.parentElement?.closest('.closed,.far')?.className||'drawn']++;return style(element,...rest);};
        OrreryScreenRecord.record('timer');done(seen);})));
    })()""")
    assert read["closed"] == read["far"] == 0 and read["drawn"] > 0


def test_screen_record_keeps_a_day(cockpit):
    js, _wait = open_agents_fixture(cockpit, {"Example": "codex"})
    # 25 hours of minutes, with one error early on and the page opened again at minute 700.
    js("""localStorage.removeItem('orrery.screen-record.v1');window.real=Date.now;window.base=real();
      for(let minute=0;minute<1500;minute++){
        Date.now=()=>base+minute*60000;
        if(minute===100)dispatchEvent(new ErrorEvent('error',{error:new RangeError('x')}));
        OrreryScreenRecord.record(minute===700?'reload':'timer')}
      Date.now=real""")
    raw = js("localStorage.getItem('orrery.screen-record.v1')")
    base = js("base")
    entries = json.loads(raw)
    minutes = [round((entry["at"] - base) / 60000) for entry in entries]
    assert minutes[0] <= 1500 - 24 * 60 and minutes[-1] == 1499
    assert minutes[-120:] == list(range(1380, 1500))
    assert set(range(690, 701)) <= set(minutes)
    assert [entry["error"]["kind"] for entry in entries if entry["error"]] == ["RangeError"]
    older = [minute for minute in minutes if 200 < minute < 600]
    assert all(8 <= after - before <= 12 for before, after in zip(older, older[1:]))
    assert len(entries) < 300 and len(raw) < 70_000
    # A full store does not throw into the page.
    assert js("""(()=>{const keep=Storage.prototype.setItem;Storage.prototype.setItem=()=>{throw new Error('full')};
      try{OrreryScreenRecord.record('timer');return true}finally{Storage.prototype.setItem=keep}})()""")


def test_screen_record_waits_for_a_pause_in_input(cockpit):
    js, _wait = open_agents_fixture(cockpit, {"Example": "codex"})
    timed = "OrreryScreenRecord.read().filter(entry=>entry.why==='timer')"
    pause = "new Promise(done=>setTimeout(done,6000))"
    key = "dispatchEvent(new KeyboardEvent('keydown'))"
    js(f"""window.real=Date.now;window.later=real()+120000;Date.now=()=>later;{key};
       window.styled=0;const style=getComputedStyle;
       window.getComputedStyle=(...a)=>{{if(new Error().stack.includes('screen_record'))styled++;return style(...a)}}""")
    before = js(timed + ".length")
    js(pause)
    assert js(timed + ".length") == before
    # Long overdue with the input going on: an entry is written without reading any style.
    js(f"later+=3600000;{key}")
    js(pause)
    entry = js(timed + ".at(-1)")
    assert js(timed + ".length") == before + 1 and js("styled") == 0
    assert entry["elements"] > 100
    assert [entry[name] for name in ("layered", "rows", "skipped", "mailRows")] == [None] * 4
    # The input pauses: the next check takes the full entry.
    js("later+=10000")
    js(pause)
    entry = js(timed + ".at(-1)")
    assert js("styled") > 0 and entry["layered"] > 0 and entry["mailRows"] is not None
