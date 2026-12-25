"""Dictation takes Enter only in the editor, and its draft stays with the agent it was said to."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_conversation_review_regressions import cockpit, open_agents_fixture, select_default_view  # noqa: E402,F401
from test_model_switch_browser import SETUP as MODEL_SWITCH  # noqa: E402
import test_voice_fold as fold  # noqa: E402

TERMINAL = "panes.get(activeId).term.textarea"
ROW = "rosterEl.querySelector('[data-agent=\"Example\"]')"


def press(client, key="Enter", **more):
    code = {"Enter": 13, "Tab": 9, "ArrowUp": 38, "ArrowDown": 40}.get(key, ord(key[0].upper()))
    text = {"Enter": "\r"}.get(key, key if len(key) == 1 else "")
    client.call("Input.dispatchKeyEvent", type="keyDown", key=key, windowsVirtualKeyCode=code,
                **({"text": text} if text else {}), **more)
    client.call("Input.dispatchKeyEvent", type="keyUp", key=key, windowsVirtualKeyCode=code)


def click(client, js, element):
    x, y = js(f"(()=>{{const r={element}.getBoundingClientRect();return [r.left+Math.min(40,r.width/2),r.top+r.height/2]}})()")
    for kind in ("mousePressed", "mouseReleased"):
        client.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)


def dictate(cockpit, monkeypatch, program="codex", text="Run the tests"):
    """Start Dictation with the real terminal and composer. The send stops once it is recorded."""
    js, wait, client, _, _ = cockpit
    opened = open_agents_fixture

    def open_fixture(page, _programs, **options):
        # The Reader would cover the terminal.
        select_default_view(js, "terminal")
        result = opened(page, {"Example": program, "Other": program}, **options)
        js("""window.sent=[];window.keys=[];
          // Every send asks who it is for. Record it there and stop.
          addresseesFor=draft=>{sent.push(draft);promptInput.value='';promptCard.refresh();throw 'recorded'};
          addEventListener('error',event=>{if(event.error==='recorded')event.preventDefault()});
          // This gateway can say when the last words are in.
          const json=Response.json.bind(Response);
          Response.json=(value,...rest)=>json(value.ticket?{...value,finish:true}:value,...rest);""")
        return result

    monkeypatch.setattr(fold, "open_agents_fixture", open_fixture)
    fold.start_voice(cockpit)
    js("finishStartup()")
    wait("voiceStatus.textContent==='Listening'")
    js("""// A terminal takes the focus only after its first picture.
      endPaneSnapshot(panes.get(activeId));
      panes.get(activeId).term.onData(data=>keys.push(data))""")
    wait(f"getComputedStyle({TERMINAL}).visibility==='visible'")

    def say(words=text):
        js(f"emit({{generation:window.generation??0,text:{words!r}}})")
        wait("promptInput.value!==''")
    return js, wait, client, say


def speak(js, sound=1, frames=4):
    """Audio frames as the capture worklet sends them, before any text."""
    js(f"""(()=>{{for(let i=0;i<{frames};i++)
      capture.onmessage({{data:{{generation:window.generation??0,pcm:new Uint8Array([{sound},0]).buffer,level:.1}}}})}})()""")


def finish(js):
    js("try{emit({generation:window.generation??0,finished:true})}catch(error){if(error!=='recorded')throw error}")


@pytest.mark.parametrize("pending", [False, True])
@pytest.mark.parametrize("focus", ["terminal", "row", "page"])
def test_enter_outside_the_editor_does_not_send_dictated_text(cockpit, monkeypatch, focus, pending):
    js, wait, client, say = dictate(cockpit, monkeypatch)
    js({"terminal": TERMINAL + ".focus()", "row": ROW + ".focus()", "page": "document.activeElement.blur()"}[focus])
    if pending:
        speak(js)
    else:
        say()
    press(client)
    assert js("[sent,keys,voiceStatus.textContent]") == [[], ["\r"] if focus == "terminal" else [], "Listening"]
    if pending:
        say()
    assert js("promptInput.value") == "Run the tests"


@pytest.mark.parametrize("terminal", [False, True])
@pytest.mark.parametrize("pending", [False, True])
def test_enter_after_recipient_switch(cockpit, monkeypatch, terminal, pending):
    js, wait, client, say = dictate(cockpit, monkeypatch)
    if pending:
        speak(js)
    else:
        say()
    js("""openFixtureAgent('Other');finishAgentAttach('Other',2);
        endPaneSnapshot(panes.get(activeId));panes.get(activeId).term.onData(data=>keys.push(data))""")
    wait(f"activeSession()==='Other'&&getComputedStyle({TERMINAL}).visibility==='visible'")
    js(TERMINAL + ".focus()" if terminal else "document.activeElement.blur()")
    assert js("document.activeElement===" + (TERMINAL if terminal else "document.body"))
    press(client)
    assert js("[sent,keys,voiceStatus.textContent]") == [[], ["\r"] if terminal else [], "Listening"]
    if pending:
        say()
        # Attaching the new terminal may focus it asynchronously.
        js(TERMINAL + ".focus()" if terminal else "document.activeElement.blur()")
        press(client)
        assert js('[sent,keys]') == [[], ['\r', '\r'] if terminal else []]
    js("promptInput.focus()")
    press(client)
    assert js("sent") == []
    js("openFixtureAgent('Example');finishAgentAttach('Example',1)")
    wait("activeSession()==='Example'")
    assert js("promptInput.value") == "Run the tests"


def test_words_after_the_send_button_stay_with_their_agent(cockpit, monkeypatch):
    js, wait, client, say = dictate(cockpit, monkeypatch)
    speak(js)
    say()
    click(client, js, "promptSendBtn")
    finish(js)
    assert js("sent") == ["Run the tests"]
    js("const now=performance.now.bind(performance);performance.now=()=>now()+1500")
    speak(js)
    js("openFixtureAgent('Other');finishAgentAttach('Other',2)")
    wait("activeSession()==='Other'")
    say("Update the docs")
    js("promptInput.focus()")
    press(client)
    finish(js)
    assert js("[sent.length,promptInput.value]") == [1, "Update the docs"]
    js("openFixtureAgent('Example');finishAgentAttach('Example',1)")
    wait("activeSession()==='Example'")
    js("promptInput.focus()")
    press(client)
    finish(js)
    assert js("sent") == ["Run the tests", "Update the docs"]


def test_words_said_at_two_agents_wait_for_a_click(cockpit, monkeypatch):
    js, wait, client, say = dictate(cockpit, monkeypatch)
    say()
    js("openFixtureAgent('Other');finishAgentAttach('Other',2)")
    wait("activeSession()==='Other'")
    speak(js)
    say("and the docs")
    for name, pane in (("Other", 2), ("Example", 1)):
        js(f"openFixtureAgent('{name}');finishAgentAttach('{name}',{pane})")
        wait(f"activeSession()==='{name}'")
        js("promptInput.focus()")
        press(client)
        finish(js)
        assert js("[sent,promptInput.value]") == [[], "Run the tests and the docs"]
    click(client, js, "promptInput")
    press(client)
    assert js("sent") == ["Run the tests and the docs"]


@pytest.mark.parametrize("way", ["back to draft", "history", "model switch"])
def test_a_message_put_back_does_not_leave_with_the_last_words(cockpit, monkeypatch, way):
    js, wait, client, say = dictate(cockpit, monkeypatch)
    if way == "model switch":
        js("currentAgentNamed=name=>currentAgents.find(agent=>agent.name===name);" + MODEL_SWITCH + ";act('work');pick()")
        wait("said().includes('Last 32')||said().includes('last 32')")
        js("type('For the other agent.');sendPrompt();promptRecipients.set(['Other']);0")
        assert js("[promptInput.value,said().includes('After this reply')]") == ["", True]
    else:
        js("""promptInput.value='For the other agent.';pushPromptHistory(promptInput.value);
          markUnconfirmedSend(promptInput.value,[{name:'Example'}]);promptInput.value='';
          openFixtureAgent('Other');finishAgentAttach('Other',2)""")
        wait("activeSession()==='Other'&&!promptUnconfirmed.hidden")
    js("promptInput.focus()")
    speak(js)
    press(client)
    wait("voiceStatus.textContent==='Finishing'")
    if way == "history":
        press(client, "ArrowUp")
    else:
        click(client, js, "promptUnconfirmedAgain" if way == "back to draft" else "document.querySelector('.switch-action')")
    assert js("promptInput.value") == "For the other agent."
    say()
    finish(js)
    assert js("[sent,promptInput.value]") == [[], "For the other agent.Run the tests"]
    press(client)
    assert js("sent") == ["For the other agent.Run the tests"]


@pytest.mark.parametrize("intent", ["click", "edit", "recipient", "close-click", "reconnect"])
def test_explicit_editor_intent_after_dictation(cockpit, monkeypatch, intent):
    js, wait, client, say = dictate(cockpit, monkeypatch)
    say()
    if intent == "reconnect":
        js("captureComposerTarget=()=>({session:'Example',incarnation:'new'});promptInput.focus()")
    else:
        js("openFixtureAgent('Other');finishAgentAttach('Other',2)")
        wait("activeSession()==='Other'")
        if intent == "close-click":
            js("voiceClose.click()")
        if intent.endswith("click"):
            click(client, js, "promptInput")
        else:
            js("promptInput.focus()")
            if intent == "edit":
                client.call("Input.insertText", text="!")
            else:
                js("promptRecipients.set(['Other']);promptInput.focus()")
        assert js("document.activeElement===promptInput")
    press(client)
    assert js("sent") == ["Run the tests!" if intent == "edit" else "Run the tests"]


@pytest.mark.parametrize("history", [True, False])
def test_sent_dictation_does_not_bind_the_next_draft(cockpit, monkeypatch, history):
    js, wait, client, say = dictate(cockpit, monkeypatch)
    say()
    js("promptInput.focus()")
    press(client)
    assert js("sent") == ["Run the tests"]
    js("openFixtureAgent('Other');finishAgentAttach('Other',2)")
    wait("activeSession()==='Other'")
    js("promptInput.focus()")
    if history:
        js("pushPromptHistory('Run the tests')")
        press(client, "ArrowUp", code="ArrowUp")
    else:
        js("promptInput.value='New draft';promptCard.refresh()")
    press(client)
    assert js("sent") == ["Run the tests", "Run the tests" if history else "New draft"]
