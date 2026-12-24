"""A backend without the app's reading channel says so instead of dropping a button."""
import time

import pytest

from test_conversation_pdf_edit import EDITOR, NOTES, WIDTH, add_note, pdf_edit
from test_conversation_review_regressions import cockpit
from test_pdf_player import FAKE_VOICE, press

# Each preparation waits for the test's own `answer(true)` or `answer(false)`, and
# gives another grant ('n...') than the plain one ('m...'), as the backend does.
SLOW_VOICE = """(() => {
  const source=OrreryConversationSource.Source.prototype,request=source.pathRequest;
  window.plain=0;window.refused=null;
  const reference=source.reference;source.reference=async(...args)=>{plain++;return reference(...args);};
  source.documentMedia=async({media})=>{
    if(media===refused)throw new Error('The file changed during this read. Select it again.');
    return {url:'/telemetry/conversation/markdown-media?media='+media,mime:'application/pdf'};};
  source.pathRequest=async(path,body,...rest)=>request(path,{...body,media:body.media==='n'.repeat(32)?'m'.repeat(32):body.media},...rest);
})();""" + FAKE_VOICE.replace("prepareRecorded=async()=>({", "prepareRecorded=async()=>await new Promise(done=>{window.answer=done;})&&({").replace("media:'m'.repeat(32)", "media:'n'.repeat(32)")
SHOWN = "document.querySelector('.conversation-preview-pdf iframe')?.getAttribute('src').slice(-1)"
CLOSE = "document.querySelector('.conversation-preview-close').click();"
CHIP = "document.querySelector('.conversation-files .conversation-file').click()"
WAIT = "document.querySelector('.conversation-preview-pdf-speech-wait')"
PLAY = "document.querySelector('.conversation-preview-pdf-speech')"
NOTICE = "document.querySelector('.conversation-preview > .conversation-preview-notice')"


@pytest.mark.parametrize('app', [True, False], ids=['no-channel', 'cause-unknown'])
def test_text_that_cannot_be_selected_is_told_and_areas_still_work(pdf_edit, app):
    js, wait, client, drag, at = pdf_edit
    if app:
        js("paperReaderOn=true")
    js("editPages=editPages.map(page=>({...page,pages:null,lines:[]}));" + CLOSE + CHIP)
    wait("document.querySelector('.conversation-preview-add-pdf-note')!==null")
    js("document.querySelector('.conversation-preview-add-pdf-note').click()")
    wait("document.querySelector('.conversation-pdf-region-surface[data-page] img')?.naturalWidth===" + str(WIDTH))
    status = "document.querySelector('.conversation-pdf-region-status')"
    wait(f"{status}.textContent!==''")
    assert js(f"[{status}.textContent,getComputedStyle({status}).display!=='none']") == [
        ('Text selection is unavailable until ORRERY restarts its backend.' if app else
         'The text of this page could not be read, so it cannot be selected.') +
        ' You can still draw an area to add a note.', True]
    drag(1, (800, 900), (4700, 1700))
    wait("!document.querySelector('.conversation-pdf-region-editor').hidden")


def test_an_app_switched_on_keeps_the_button_and_says_why(pdf_edit):
    js, wait, client, _, _ = pdf_edit
    js("paperReaderOn=true;" + CLOSE + CHIP)
    wait(WAIT + '!==null')
    js(WAIT + '.click()')
    assert js(NOTICE + '.textContent') == js(WAIT + '.title') == 'Read aloud is unavailable until ORRERY restarts its backend.'


def test_switched_off_nothing_about_reading_appears(pdf_edit):
    js, wait, client, _, _ = pdf_edit
    # Even if a backend said that it is ready.
    js("window.asked=[];window.plainSend=WebSocket.prototype.send;"
       "WebSocket.prototype.send=function(text){asked.push(String(text));return plainSend.call(this,text);};"
       "handle({type:'paper-ready'});" + CLOSE + CHIP)
    wait("document.querySelector('.conversation-preview-add-pdf-note')!==null&&document.querySelector('.conversation-reveal')!==null")
    js("document.querySelector('.conversation-preview-add-pdf-note').click()")
    wait("document.querySelector('.conversation-pdf-region-surface[data-page] img')?.naturalWidth===" + str(WIDTH))
    assert js(f"[{WAIT},{PLAY},document.querySelector('.conversation-pdf-player'),"
              "document.querySelector('script[src*=\"paper_speech\"]')].every(item=>item===null)")
    assert js("asked.filter(text=>text.includes('paper-'))") == []


APPS = {'browser': '', 'older app': "throw 'Command paper_speech_enabled not found'", 'off': 'return false', 'on': 'return true'}


@pytest.mark.parametrize('app', APPS)
def test_only_an_app_switched_on_expects_a_reader(cockpit, app):
    js, wait, client, *_ = cockpit
    if APPS[app]:
        client.call('Page.addScriptToEvaluateOnNewDocument', source="window.asked=0;window.__TAURI__={core:{invoke:async command=>{"
                    "if(command!=='paper_speech_enabled')throw 'not in this test';asked++;" + APPS[app] + "}}}")
    js("window.stale=true;location.reload()")
    wait("!window.stale&&document.readyState==='complete'&&typeof paperReaderSwitch==='object'&&typeof conversationView==='object'")
    assert js("paperReaderSwitch.then(on=>[on,paperReaderSpeech.missing])") == [app == 'on', app == 'on']
    assert js('window.asked??null') == (1 if APPS[app] else None)


def slow(js, wait):
    js("window.answer=null;" + SLOW_VOICE)
    wait("typeof answer==='function'")


def shown_plain(js, wait):
    """Nothing came in time: the plain grant is shown."""
    slow(js, wait)
    wait(SHOWN + "==='m'&&" + WAIT + "!==null")


def test_a_grant_that_comes_in_time_is_the_one_shown(pdf_edit):
    js, wait, client, _, _ = pdf_edit
    slow(js, wait)
    js('answer(true)')
    wait(PLAY + '!==null&&' + WAIT + '===null')
    assert js(f'[{SHOWN},plain]') == ['n', 0]


def test_a_late_read_aloud_moves_nothing_until_it_is_pressed(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    shown_plain(js, wait)
    assert js(f"[{WAIT}.title,{WAIT}.textContent.trim(),{NOTICE}.textContent.includes('Read aloud'),{PLAY}===null]") == [
        'Read aloud is getting ready.', '', False, True]
    # One note is added and another is being written on page 2.
    js("document.querySelector('.conversation-preview-add-pdf-note').click()")
    wait("document.querySelector('.conversation-pdf-region-surface[data-page=\"2\"]')!==null")
    drag(1, (800, 1700), (4700, 1700))
    wait(f"!{EDITOR}.hidden")
    add_note(js, wait, 'First note', 1)
    js("(()=>{const page=document.querySelector('.conversation-pdf-region-pageno input');page.value='2';"
       "page.dispatchEvent(new Event('change',{bubbles:true}));})()")
    wait("document.querySelector('.conversation-pdf-region-surface[data-page=\"2\"] img').naturalWidth>0")
    drag(2, (800, 1700), (4700, 1700))
    wait(f"!{EDITOR}.hidden")
    js(f"(()=>{{const t={EDITOR}.querySelector('textarea');t.value='Unfinished';t.dispatchEvent(new Event('input',{{bubbles:true}}));}})()")
    js("window.frame=document.querySelector('.conversation-preview iframe');answer(true)")
    wait(f"{WAIT}.title.startsWith('Read aloud is ready.')")
    time.sleep(.5)
    assert js(f"[{SHOWN},frame.isConnected,{EDITOR}.hidden,{EDITOR}.querySelector('textarea').value]") == ['m', True, False, 'Unfinished']
    press(js, client, WAIT)
    wait("window.voice.opens.length>0")
    assert js('voice.opens[0][0]') == 2  # from the page that was in view
    assert js(f"[{SHOWN},frame.isConnected,{WAIT}===null,{PLAY}.getAttribute('aria-pressed')]") == ['n', False, True, 'true']
    # The page view asks again for the note left unfinished, and the added one stays.
    wait(f"{EDITOR}&&!{EDITOR}.hidden&&{EDITOR}.querySelector('textarea').value==='Unfinished'")
    assert js(NOTES) == 1
    # The pages were open for notes before the press, so they outlive the reading.
    js("document.querySelector('.conversation-pdf-player button[aria-label=\"Close reading\"]').click()")
    assert js("!document.querySelector('.conversation-pdf-edit').hidden")


def test_a_failed_read_aloud_can_be_tried_again(pdf_edit):
    js, wait, client, _, _ = pdf_edit
    shown_plain(js, wait)
    js('answer(false)')
    wait(f"{WAIT}.title.startsWith('Read aloud could not get ready.')")
    js(f'answer=null;{WAIT}.click()')
    assert js(NOTICE + '.textContent') == 'Read aloud is getting ready.'
    wait("typeof answer==='function'")
    js('answer(true)')
    wait(NOTICE + ".textContent.startsWith('Read aloud is ready.')")
    assert js(SHOWN) == 'm'


@pytest.mark.parametrize('grant', ['m', 'n'], ids=['before-ready', 'after-ready'])
def test_a_pdf_saved_again_is_not_replaced_by_the_press(pdf_edit, grant):
    js, wait, client, _, _ = pdf_edit
    shown_plain(js, wait)
    js('answer(true)')
    wait(f"{WAIT}.title.startsWith('Read aloud is ready.')")
    js(f"window.frame=document.querySelector('.conversation-preview iframe');refused='{grant}'.repeat(32);{WAIT}.click()")
    wait(NOTICE + ".textContent==='This PDF may have changed since it was shown. Open it again to read it aloud.'")
    assert js(f'[{SHOWN},frame.isConnected,{PLAY}===null]') == ['m', True, True]


def test_a_closed_pdf_gets_no_late_read_aloud(pdf_edit):
    js, wait, client, _, _ = pdf_edit
    shown_plain(js, wait)
    js(CLOSE + 'answer(true)')
    time.sleep(.3)
    assert js(f"{PLAY}===null&&{WAIT}===null&&document.querySelector('.conversation-pdf-player')===null")
