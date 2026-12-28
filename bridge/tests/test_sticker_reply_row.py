"""An answered sticker stays an ordinary message bubble in the conversation."""
import json

from test_conversation_review_regressions import cockpit, open_agents_fixture


def _event(event_id, text, *, role="user", ts="2026-12-01T05:00:00Z", **extra):
    return dict(id=event_id, role=role, kind="text", text=text, ts=ts, **extra)


def _open_events(cockpit, events, program="codex"):
    js, wait = open_agents_fixture(cockpit, {"Example": program})
    js("""OrreryConversationSource.Source.prototype.read=async()=>({
      mode:'cursor',after:'end',events:""" + json.dumps(events) + """});
      openFixtureAgent('Example');finishAgentAttach('Example',1);conversationView.open()""")
    wait("document.querySelectorAll('.conversation-event').length>=" + str(len(events)))
    return js, wait


def test_sticker_replies_stay_ordinary_messages(cockpit):
    image_ref = {"kind": "image", "id": "a" * 32, "label": "screen.png", "input_image": True}
    events = [
        _event("short", "[Sticker] Deploy staging now?\n\nYes, proceed"),
        _event("code", "[Sticker] Command?\n\nRun this:\n```sh\npython3 -m unittest\n```"),
        _event("image", "[Sticker] Check layout?\n\nLooks sharp\n[image attachment]",
               input_images=True, input_image_count=1, input_image_marker="suffix", references=[image_ref]),
    ]
    js, wait = _open_events(cockpit, events)
    js("""(()=>{const text='[Sticker] Which branch?\\n\\nrelease-12';
      document.dispatchEvent(new CustomEvent('oc:prompt-sending',{detail:{name:'Example',attemptId:'att-1',
        text,displayText:text,startedAt:Date.now(),attachments:[]}}));})()""")
    wait("Boolean(document.querySelector('.conversation-submission'))")
    assert js("document.querySelectorAll('.conversation-sticker-reply,.conversation-sticker-toggle').length") == 0
    for event_id, question, answer in (("short", "Deploy staging now?", "Yes, proceed"),
                                       ("code", "Command?", "python3 -m unittest"),
                                       ("image", "Check layout?", "Looks sharp")):
        text = js(f"document.querySelector('[data-event-id=\"{event_id}\"] .conversation-text').textContent")
        assert "[Sticker]" in text and question in text and answer in text
    sent = js("document.querySelector('.conversation-submission .conversation-submission-text').textContent")
    assert "[Sticker]" in sent and "Which branch?" in sent and "release-12" in sent
