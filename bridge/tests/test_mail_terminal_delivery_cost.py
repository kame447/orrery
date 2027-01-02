"""Bound the terminal notice reply search without changing retained Mail."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest


def test_terminal_warning_reply_scan_short_circuits_without_changing_meaning():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is unavailable")
    source = (Path(__file__).resolve().parents[1] / "mail_view.js").read_text(encoding="utf-8")

    def section(start, end):
        assert source.count(start) == source.count(end) == 1
        left = source.index(start)
        return source[left:source.index(end, left)]

    # Run the exact production predicate and its two pure helpers. The Map is
    # private to the fixture; count yielded rows without patching browser globals.
    js = section("function chronological(", "function partyMatchesQualifiedName(")
    js += section("function undelivered(", "function undeliveredHtml(")
    js += r"""
let byId;
class CountingMap extends Map {
  visits=0;
  *values(){for(const item of super.values()){this.visits++;yield item;}}
}
const rec=(id,more={})=>({key:String(id),id,ts:10+id,sender:'Other',thread:'separate',
  recipients:[{name:'Recipient',kind:'to'}],...more});
function run(kind){
  const req=rec(1,{sender:'Requester',thread:kind==='fallback'?'':'t',
    recipients:[{name:'Gone'},{name:'OtherGone'}],
    terminal:{Gone:{state:kind==='shown'?'shown':'no_session'},OtherGone:{state:'no_session'}}});
  const reply=rec(2,{sender:'Gone',thread:kind==='fallback'?'1':'t',
    recipients:[{name:'Requester'}],
    ...(kind==='peer'?{peer:true}:kind==='wrong-thread'?{thread:'x'}:
      kind==='wrong-recipient'?{recipients:[{name:'Other'}]}:
      kind==='earlier'?{ts:1}:kind==='unthreaded'?{thread:''}:{})});
  const items=[req,...Array.from({length:3999},(_,i)=>rec(i+3))];
  if(kind!=='none'&&kind!=='shown')items[kind==='late'?3999:1]=reply;
  byId=new CountingMap(items.map(m=>[m.key,m]));
  const names=kind==='partial'?['Gone','OtherGone']:['Gone'];
  const text=undelivered(req,names);
  return {text,visits:byId.visits,retained:byId.size};
}
const kinds=['early','late','none','peer','wrong-thread','wrong-recipient',
  'earlier','unthreaded','fallback','partial','shown'];
const out=Object.fromEntries(kinds.map(kind=>[kind,run(kind)]));
// A later explicit reply still takes effect without changing the warning's
// original terminal record or retaining a result across renders.
const req=rec(1,{sender:'Requester',thread:'t',recipients:[{name:'Gone'}],
  terminal:{Gone:{state:'no_session'}}});
byId=new CountingMap([[req.key,req]]);
const initial=undelivered(req,['Gone']);
const reply=rec(2,{sender:'Gone',thread:'t',recipients:[{name:'Requester'}]});
byId.set(reply.key,reply);
out.transition=[initial,undelivered(req,['Gone']),byId.size,req.terminal.Gone.state];
process.stdout.write(JSON.stringify(out));
"""
    result = subprocess.run([node, "-"], input=js, text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    got = json.loads(result.stdout)
    missing = "Gone had no open terminal, so the notice did not appear."
    for kind in ("none", "peer", "wrong-thread", "wrong-recipient", "earlier", "unthreaded"):
        assert got[kind] == dict(text=missing, visits=4000, retained=4000), kind
    assert got["early"] == got["fallback"] == dict(text="", visits=2, retained=4000)
    assert got["late"] == dict(text="", visits=4000, retained=4000)
    assert got["partial"] == dict(text="Other" + missing, visits=4002, retained=4000)
    assert got["shown"] == dict(text="", visits=0, retained=4000)
    assert got["transition"] == [missing, "", 2, "no_session"]
