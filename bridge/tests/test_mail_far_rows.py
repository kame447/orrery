"""Mail rows far from the view are not drawn (far_rows.js): the list must behave as before."""
import json

import pytest

from test_conversation_review_regressions import cockpit, open_agents_fixture

SEND = """((count)=>{const names=['Alfa','Bravo','Carol','Delta','Echo','Fox'];
  document.dispatchEvent(new CustomEvent('oc:mail',{detail:{messages:Array.from({length:count},()=>{
    const id=(window.mailId=(window.mailId||0)+1);
    return {id,ts:1700000000+id,sender:names[id%6],recipients:[{name:names[(id+1)%6],kind:'to'}],
      subject:'Subject '+id+(id%3?'':' with a much longer title that wraps in the narrow rail of the cockpit'),
      excerpt:'Excerpt '+id,importance:id%11?'':'high'};})}}));})"""
SKIPPED = """[...document.querySelectorAll('.mailcards>*')]
  .filter(row=>getComputedStyle(row).contentVisibility==='auto').length"""
SETTLE = "new Promise(done=>setTimeout(done,500))"


@pytest.mark.parametrize("view", ["timeline", "recipient"])
def test_far_mail_rows_are_skipped_without_changing_the_list(cockpit, view):
    js, wait = open_agents_fixture(cockpit, {"Example": "codex"})
    js(f"localStorage.setItem('oc-mail-view',{json.dumps(view)});"
       "document.dispatchEvent(new CustomEvent('oc:prefs-changed',{detail:{keys:['oc-mail-view']}}))")
    js(SEND + "(300)")
    wait(SKIPPED + ">0")
    js(SETTLE)
    js("""window.cards=document.querySelector('.mailcards');window.list=cards.parentElement;
        window.drawAll=()=>{const s=document.createElement('style');s.id='drawAll';
          s.textContent='.mailcards>*{content-visibility:visible!important}';document.head.append(s)};""")
    skipped_height = js("list.scrollHeight")
    js("drawAll()")
    assert js("list.scrollHeight") == skipped_height
    # A new mail moves what is being read by the same distance with and without skipping.
    moved = """(()=>{const row=[...cards.querySelectorAll('.mail-assignment')]
          .find(r=>r.getBoundingClientRect().top>=list.getBoundingClientRect().top),
          top=row.getBoundingClientRect().top;SEND(1);
        return new Promise(done=>setTimeout(()=>done(Math.round(row.getBoundingClientRect().top-top)),700))})()"""
    moved = moved.replace("SEND(1)", SEND + "(1)")
    js("list.scrollTop=list.scrollHeight/2")
    js(SETTLE)
    drawn = js(moved)
    js("document.getElementById('drawAll').remove()")
    js("list.scrollTop=list.scrollHeight/2")
    js(SETTLE)
    assert js(moved) == drawn
    # Selecting text draws every row; letting go skips the far ones again, in place.
    js("list.scrollTop=0")
    js(SETTLE)
    height = js("list.scrollHeight")
    js("getSelection().selectAllChildren(cards)")
    js(SETTLE)
    assert js(SKIPPED) == 0 and js("list.scrollHeight") == height
    js("window.kept=cards.lastElementChild;window.clone=kept.cloneNode(true);kept.replaceWith(clone)")
    js(SETTLE)
    assert js(SKIPPED) == 0
    js("clone.replaceWith(kept)")  # the copy has none of the row's handlers
    js("getSelection().removeAllRanges()")
    wait(SKIPPED + ">0")
    # A row far down can still be reached by the keyboard, found, and opened.
    js("window.lastRow=[...cards.querySelectorAll('.mail-assignment')].at(-2)")
    subject = js("lastRow.querySelector('.mail-subject').textContent")
    js("lastRow.querySelector('button.mail-row-open').focus()")
    assert js("document.activeElement===lastRow.querySelector('button.mail-row-open')")
    js(SETTLE)
    assert js("lastRow.getBoundingClientRect().bottom<=list.getBoundingClientRect().bottom+1")
    js("list.scrollTop=0;getSelection().removeAllRanges()")
    js(SETTLE)
    # true/false only: the text is searchable. Whether the match is scrolled into view is not checked.
    assert js(f"window.find({json.dumps(subject)},false,false,true)")
    js("getSelection().removeAllRanges()")
    js("lastRow.querySelector('button.mail-row-open').click()")
    wait("!document.querySelector('.maildrawer').hidden")


def test_a_new_mail_does_not_lay_out_each_row_of_a_skipped_group(cockpit):
    client = cockpit[2]
    client.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "no-preference"}])
    js, wait = open_agents_fixture(cockpit, {"Example": "codex"})
    js("localStorage.setItem('oc-mail-view','recipient');"
       "document.dispatchEvent(new CustomEvent('oc:prefs-changed',{detail:{keys:['oc-mail-view']}}))")
    js(SEND + "(600)")
    wait(SKIPPED + ">0")
    js("new Promise(done=>setTimeout(done,1300))")
    client.call("Performance.enable")
    layouts = lambda: {m["name"]: m["value"] for m in client.call("Performance.getMetrics")["metrics"]}["LayoutCount"]
    before = layouts()
    js(SEND + "(1)")
    assert layouts() - before < 40
