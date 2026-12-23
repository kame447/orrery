"""Rows far from the view are not drawn (conversation_view.js skipFarRows): nothing may move for it."""
import json

from test_conversation_review_regressions import open_agents_fixture, wait_reading_layout
from test_voice_fold import cockpit


def test_skipping_far_rows_keeps_heights_and_selection_keys(cockpit):
    js, wait = open_agents_fixture(cockpit, {"Example": "codex"})
    events = [dict(id=str(i), kind="text", role="user" if i % 2 else "assistant", ts="2026-01-01T10:42:00Z",
                   text=f"Message {i}\n" + "\n".join(f"line {n} of {i}" for n in range(3 + i % 5)))
              for i in range(120)]
    page = dict(ok=True, provider="codex", mode="cursor", before="f:0", after="f:120", has_older=False,
                has_newer=False, events=events)
    js("window.farPage=" + json.dumps(page))
    js("""OrreryConversationSource.Source.prototype.read=async(_name,opt={})=>
        opt.after?{...farPage,events:[],unchanged:true}:farPage;
        openFixtureAgent('Example');finishAgentAttach('Example',1);conversationView.open()""")
    wait("document.querySelectorAll('.conversation-events>.conversation-far').length>20")
    wait_reading_layout(js, timeout=5)
    skipping = js("document.querySelector('.conversation-scroll').scrollHeight")
    js("""window.drawAll=document.createElement('style');
        drawAll.textContent='.conversation-events>*{content-visibility:visible!important}';document.head.append(drawAll)""")
    assert js("document.querySelector('.conversation-scroll').scrollHeight") == skipping
    js("drawAll.remove()")
    # A selection across skipped rows draws them; the view must not move for it.
    moved = js("""new Promise(done=>{const s=document.querySelector('.conversation-scroll'),
        t=[...s.querySelectorAll('.conversation-event .conversation-text')],top=s.scrollTop;
        const r=document.createRange();r.setStart(t[0],0);r.setEnd(t.at(-1),t.at(-1).childNodes.length);
        getSelection().removeAllRanges();getSelection().addRange(r);
        setTimeout(()=>done([Math.abs(s.scrollTop-top),s.scrollHeight]),600)})""")
    assert moved == [0, skipping]
    # The reply key for a passage in one message stays.
    js("""(()=>{const t=[...document.querySelectorAll('.conversation-event .conversation-text')].at(-1);
        getSelection().removeAllRanges();const r=document.createRange();r.selectNodeContents(t);getSelection().addRange(r);
        t.dispatchEvent(new Event('pointerup',{bubbles:true}))})()""")
    wait("document.querySelector('.conversation-selection-reply')?.hidden===false")
    js("new Promise(done=>setTimeout(done,600))")
    assert js("document.querySelector('.conversation-selection-reply').hidden===false")


def test_far_rows_are_measured_again_after_the_width_or_text_size_changes(cockpit):
    js, wait = open_agents_fixture(cockpit, {"Example": "codex"})
    events = [dict(id=str(i), kind="text", role="user" if i % 2 else "assistant", ts="2026-01-01T10:42:00Z",
                   text=f"Message {i} " + "words that wrap differently at another width " * (3 + i % 7))
              for i in range(120)]
    page = dict(ok=True, provider="codex", mode="cursor", before="f:0", after="f:120", has_older=False,
                has_newer=False, events=events)
    js("window.farPage=" + json.dumps(page))
    js("""OrreryConversationSource.Source.prototype.read=async(_name,opt={})=>
        opt.after?{...farPage,events:[],unchanged:true}:farPage;
        openFixtureAgent('Example');finishAgentAttach('Example',1);conversationView.open()""")
    skipped = "document.querySelectorAll('.conversation-events>.conversation-far').length"
    wait(skipped + ">20")
    for change in ("list.style.maxWidth='420px'", "list.style.maxWidth=''",
                   "list.style.setProperty('--conversation-text-size','19px')"):
        js("window.list=document.querySelector('.conversation-events');" + change)
        js("new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))")
        assert js(skipped) == 0, change
        wait(skipped + ">20")
        js("new Promise(done=>setTimeout(done,300))")
        height = "document.querySelector('.conversation-scroll').scrollHeight"
        skipping = js(height)
        js("""window.drawAll=document.createElement('style');
            drawAll.textContent='.conversation-events>*{content-visibility:visible!important}';document.head.append(drawAll)""")
        assert js(height) == skipping, change
        js("drawAll.remove()")
