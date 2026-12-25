"""Whole-reply Copy: the recorded Markdown of one reply, from one plain button per row."""
import json

import pytest

from test_conversation_review_regressions import open_agents_fixture
from test_voice_fold import cockpit  # noqa: F401  (fixture)

REPLY = ("## Result\n\n- **one** `code`\n- [link](https://example.com)\n\n```python\nprint('x')\n```\n\n"
         "| a | b |\n|---|---|\n| 1 | 2 |\n\nLast line  \n")
STICKER = "[Sticker] Go on?\n\nYes"
QUOTE = "Reference: Example · assistant\nRecorded message: last\n> " + "Quoted words " * 20 + "\n\nNext request"


def open_reader(cockpit, events):  # noqa: F811
    js, wait = open_agents_fixture(cockpit, {"Example": "codex"})
    page = dict(ok=True, provider="codex", mode="cursor", before="f:0", after="f:9", has_older=False,
                has_newer=False, events=events)
    js("window.copyPage=" + json.dumps(page))
    js("""window.copied=[];window.copyFails=false;
        Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>{
          if(copyFails)throw new Error('denied');copied.push(text);}}});
        OrreryConversationSource.Source.prototype.read=async(_name,opt={})=>
          opt.after?{...copyPage,events:[],unchanged:true}:copyPage;
        openFixtureAgent('Example');finishAgentAttach('Example',1);conversationView.open();
        window.row=id=>document.querySelector(`.conversation-event[data-event-id="${id}"]`);
        window.key=id=>row(id).querySelector('.conversation-reply-copy button')""")
    wait(f"!!document.querySelector('.conversation-event[data-event-id=\"{events[-1]['id']}\"]')")
    return js, wait


def event(key, text, role="assistant", kind="text", **extra):
    return dict(id=key, kind=kind, role=role, ts="2026-01-01T10:42:00Z", text=text, **extra)


def test_copy_gives_the_recorded_markdown_and_says_so(cockpit):  # noqa: F811
    js, wait = open_reader(cockpit, [
        event("ask", "Please check"), event("mine", "My words", role="user"), event("tool", "Read", kind="tool"),
        event("long", "Shortened", truncated=True), event("reply", REPLY), event("other", "Another reply")])
    # Only the agent's own complete replies have the button.
    assert js("[...document.querySelectorAll('.conversation-reply-copy')].map(x=>x.parentElement.dataset.eventId)") == [
        "ask", "reply", "other"]
    assert js("[key('reply').type,key('reply').getAttribute('aria-label')]") == ["button", "Copy reply"]
    # A keyboard reaches it, and the face is the code Copy's.
    js("key('reply').focus()")
    assert js("document.activeElement===key('reply')") is True
    assert js("getComputedStyle(row('reply').querySelector('.conversation-reply-copy')).opacity") == "1"
    assert js("!!row('reply').querySelector('.conversation-reply-copy .conversation-code-copy-face')") is True
    js("key('reply').click()")
    wait("row('reply').querySelector('.conversation-reply-copy [role=status]').textContent==='Copied'")
    assert js("copied") == [REPLY]
    wait("key('reply').textContent==='Copy'")
    # A mouse press takes no focus, so the button goes when the pointer leaves, also after the
    # roster moves the reader and puts the focus back.
    js("document.querySelector('.conversation-scroll').focus()")
    assert js("key('other').dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}))") is False
    js("copyFails=true;key('other').focus();key('other').click()")
    wait("row('other').querySelector('.conversation-reply-copy [role=status]').textContent==='Copy unavailable'")
    assert js("copied") == [REPLY]


def test_rows_keep_their_height_and_stay_plain_until_pointed_at(cockpit):  # noqa: F811
    js, wait = open_reader(cockpit, [event(str(i), f"Message {i}\n" + "line\n" * (i % 5)) for i in range(120)])
    wait("document.querySelectorAll('.conversation-events>.conversation-far').length>20")
    height = "document.querySelector('.conversation-scroll').scrollHeight"
    before = js(height)
    assert js("document.querySelectorAll('.conversation-reply-copy').length") == 120
    assert js("document.querySelectorAll('.conversation-code-copy-face').length") == 0
    js("""window.gone=document.createElement('style');gone.textContent='.conversation-reply-copy{display:none!important}';
        document.head.append(gone)""")
    assert js(height) == before
    js("gone.remove()")
    # A row that is not drawn gives its whole text as well.
    assert js("document.querySelector('.conversation-far .conversation-reply-copy button')!==null")
    js("document.querySelector('.conversation-far .conversation-reply-copy button').click()")
    wait("copied.length===1")
    assert js("copied[0]===copyPage.events.find(e=>e.text===copied[0])?.text") is True
    # Selecting across replies does not pick the button's word up.
    text = js("""(()=>{const s=getSelection(),r=document.createRange();r.setStart(row('110'),0);
        r.setEnd(row('112'),row('112').childNodes.length);s.removeAllRanges();s.addRange(r);return s.toString()})()""")
    assert "Message 110" in text and "Message 112" in text and "Copy" not in text


@pytest.mark.parametrize("width,touch", [(1440, False), (390, True)])
@pytest.mark.parametrize("state,sent", [("wait", "Next request"), ("work", STICKER), ("wait", QUOTE)],
                         ids=["message", "sticker", "quote"])
def test_the_last_copy_leaves_the_rows_below_it_clear(cockpit, width, touch, state, sent):  # noqa: F811
    client = cockpit[2]
    client.call("Emulation.setDeviceMetricsOverride", width=width, height=844, deviceScaleFactor=1, mobile=touch)
    client.call("Emulation.setTouchEmulationEnabled", enabled=touch)
    js, wait = open_reader(cockpit, [event("first", "First reply"), event("last", "Last reply")])
    js(f"currentAgents.forEach(a=>{{a.act_state={state!r};a.work_disp='2m 10s'}});conversationView.close();conversationView.open()")
    wait(f"!document.querySelector('.conversation-activity').hidden&&"
         f"document.querySelector('.conversation-activity').dataset.state==={state!r}")
    # The button and every word of the row below it are apart; an earlier reply's button stays at the left.
    assert js("""(()=>{const copy=key('last').getBoundingClientRect(),words=[];
        const walk=document.createTreeWalker(document.querySelector('.conversation-activity'),NodeFilter.SHOW_TEXT);
        while(walk.nextNode()){const r=document.createRange();r.selectNodeContents(walk.currentNode);
          words.push(...[...r.getClientRects()].filter(b=>b.width>2));}
        return words.length>0&&words.every(b=>b.right<=copy.left||b.left>=copy.right||b.top>=copy.bottom)})()""") is True
    assert js("Math.round(key('first').getBoundingClientRect().left-row('first').getBoundingClientRect().left)") == 0
    # A message being sent sits at the right, so the button goes back to the left. A sticker answer or a long
    # quote is as wide as the reply, and starts below the button. (Offsets: the row still flies in from the composer.)
    js(f"promptInput.value={json.dumps(sent)};sendPrompt()")
    wait("!!document.querySelector('.conversation-pending>.conversation-submission')")
    assert js("""(()=>{const last=row('last'),copy=last.querySelector('.conversation-reply-copy'),
        sent=document.querySelector('.conversation-submission');
        return [last.offsetParent===sent.offsetParent,copy.offsetLeft,
          sent.offsetLeft>=last.offsetLeft+copy.offsetWidth||
          sent.offsetTop+2>=last.offsetTop+copy.offsetTop+copy.offsetHeight]})()""") == [True, 0, True]
