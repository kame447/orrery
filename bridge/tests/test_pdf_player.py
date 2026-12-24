"""Reading a PDF aloud: the playback bar, synthesis ahead, the marker and starting part-way.

The page view and the timeline are the real ones; the native voice is a stand-in
that makes four seconds of silence for every line of the page.
"""
import pytest

from test_conversation_pdf_edit import EDITOR, NOTES, PAGES, add_note, page_text, pdf_edit, send
from test_conversation_review_regressions import cockpit

PLAY = "document.querySelector('.conversation-preview-pdf-speech')"
BAR = "document.querySelector('.conversation-pdf-player')"
KEY = "document.querySelector('.conversation-pdf-player [aria-label=\"{}\"]')"
PAGE = "document.querySelector('.conversation-pdf-player-range').getAttribute('aria-valuetext')"
STATUS = "document.querySelector('.conversation-pdf-player-status').textContent"
MARKS = "[...document.querySelectorAll('.conversation-pdf-region-spoken')]"

FAKE_VOICE = r"""(async()=>{
  if(!window.OrreryPaperSpeech)await new Promise((resolve,reject)=>{
    const script=document.createElement('script');script.src='/paper_speech.js';
    script.onload=resolve;script.onerror=reject;document.head.append(script);});
  const voice=window.voice={opens:[],nexts:0,flying:0,most:0,refused:0,order:[],widths:[],overtake:null,leases:0,revoked:0,cancelled:0,expired:false,players:[],delay:5};
  const wav=seconds=>{
    const data=seconds*48000,view=new DataView(new ArrayBuffer(44+data));
    const tag=(at,text)=>[...text].forEach((c,i)=>view.setUint8(at+i,c.charCodeAt(0)));
    tag(0,'RIFF');view.setUint32(4,data+36,true);tag(8,'WAVEfmt ');view.setUint32(16,16,true);view.setUint16(20,1,true);
    view.setUint16(22,1,true);view.setUint32(24,24000,true);view.setUint32(28,48000,true);view.setUint16(32,2,true);
    view.setUint16(34,16,true);tag(36,'data');view.setUint32(40,data,true);return [...new Uint8Array(view.buffer)];
  };
  const clip=wav(4),jobs=new Map();let serial=0,busy=false;
  const native={
    register:async()=>({kind:'registered',leaseId:'l'+(++voice.leases)}),
    revoke:async()=>{voice.revoked++;return {kind:'closed'};},
    cancel:async()=>{voice.cancelled++;},
    open:async({page,start,startText})=>{
      voice.opens.push(start===undefined?[page]:[page,start,startText]);
      if(page>editPages.length)return {kind:'blocked',reason:'page-range'};
      voice.expired=false;
      const from=start??0,left=editPages[page-1].lines.map(line=>[Math.max(from,line.start),line.start+[...line.text].length])
        .filter(([a,b])=>a<b);
      const jobId='j'+(++serial);jobs.set(jobId,left);left.expected=0;left.page=page;
      return {kind:'opened',jobId,page,pageCount:editPages.length,skipped:false};
    },
    // As the native side: a call out of order is refused and `done` comes after the
    // other replies. `overtake` lets the call after that index arrive first, once.
    next:async({jobId,index})=>{
      const spans=jobs.get(jobId);
      if(index===voice.overtake&&spans.page===1){
        voice.overtake=null;
        while(!spans.seen?.has(index+1))await new Promise(resolve=>setTimeout(resolve,1));
      }
      (spans.seen??=new Set()).add(index);
      if(index!==spans.expected){voice.refused++;voice.order.push([spans.page,index]);return {kind:'blocked',jobId,index,reason:'unavailable'};}
      spans.expected++;
      voice.most=Math.max(voice.most,++voice.flying);
      voice.widths.push([spans.page,index,voice.flying]);
      try{
        await new Promise(resolve=>setTimeout(resolve,voice.delay*(1+(7-index%7))));
        while(index===spans.length&&voice.flying>1)await new Promise(resolve=>setTimeout(resolve,voice.delay));
      }finally{voice.flying--;}
      if(voice.expired){voice.refused++;return {kind:'blocked',jobId,index,reason:'unavailable'};}
      const span=spans[index];
      if(!span)return {kind:'done',jobId,index};
      voice.nexts++;
      return {kind:'chunk',jobId,index,wav:clip,from:span[0],to:span[1],spans:[span]};
    },
  };
  let scope=null;
  const adapter=OrreryPaperSpeech.adapter({enabled:true,opaque:true,maxClips:256,native,lookupView:()=>scope,
    createPlayer:rate=>{const player=OrreryPaperSpeech.player({rate,Audio:function(){
      const audio=new window.Audio();voice.audio=audio;return audio;}});voice.players.push(player);return player;}});
  Object.defineProperty(paperReaderSpeech,'ready',{configurable:true,value:true});
  paperReaderSpeech.prepareRecorded=async()=>({preview:{ok:true,kind:'pdf',mime:'application/pdf',media:'m'.repeat(32),label:'paper.pdf',
    location:'1'.repeat(64)}});
  paperReaderSpeech.openView=async(viewer,authority)=>{scope={...authority,owner:'o',viewTicket:'t'};return true;};
  paperReaderSpeech.leaseForView=(viewer,authority)=>adapter.leaseForView(viewer,authority);
  document.querySelector('.conversation-preview-close').click();
  document.querySelector('.conversation-files .conversation-file').click();
})()"""


def press(js, client, expression):
    """A real click, so that the browser lets the audio play."""
    x, y = js(f"(()=>{{const r={expression}.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]}})()")
    for kind, held in (('mousePressed', 1), ('mouseReleased', 0)):
        client.call('Input.dispatchMouseEvent', type=kind, x=x, y=y, clickCount=1, button='left', buttons=held)


def voiced(js, wait):
    js(FAKE_VOICE)
    wait(f"{PLAY}!==null")


def start(js, wait, client):
    press(js, client, PLAY)
    wait("window.voice.audio&&!voice.audio.paused&&voice.audio.currentTime>0")
    wait(f"{MARKS}.length===1")


def line(page, number):
    return page_text(page)[number]


def marked_line(js):
    """The line of page 1 under the marker."""
    return js(f"""(() => {{
      const mark={MARKS}[0],page=mark.closest('.conversation-pdf-region-surface');
      const r=mark.getBoundingClientRect(),p=page.getBoundingClientRect();
      const x=(r.left-p.left)/p.width*10000,y=(r.top-p.top)/p.height*10000;
      return editPages[page.dataset.page-1].lines.findIndex(l=>Math.abs(l.box[1]-y)<60&&Math.abs(l.box[0]-x)<60);
    }})()""")


def test_the_book_opens_the_pages_with_one_bar_and_reads_ahead_about_a_minute(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    voiced(js, wait)
    labels = js("[...document.querySelectorAll('.conversation-preview-head .oc-tray > button')].map(b=>b.getAttribute('aria-label'))")
    assert labels == ['Reply with reference', 'Full screen PDF', 'Add notes', 'Reveal in file manager', 'Read aloud', 'Close preview']
    assert js(f"{BAR}.hidden") and js("document.querySelector('.conversation-pdf-edit').hidden")
    saved = "getComputedStyle(document.querySelector('.conversation-preview-current-pdf')).display"
    assert js(saved) != 'none'
    start(js, wait, client)
    assert js(saved) == 'none'
    assert js("!document.querySelector('.conversation-pdf-edit').hidden") and not js(f"{BAR}.hidden")
    notes = "document.querySelector('.conversation-preview-add-pdf-note')"
    assert js(f"[{PLAY}.getAttribute('aria-pressed'),{notes}.getAttribute('aria-pressed')]") == ['true', 'false']
    assert js(f"[...{BAR}.querySelectorAll(':scope > button')].slice(0,5).map(b=>b.getAttribute('aria-label'))") == \
        ['Previous sentence', 'Back 10 seconds', 'Pause', 'Forward 10 seconds', 'Next sentence']
    assert js(PAGE) == 'Page 1 of 3' and js('voice.opens') == [[1]]
    assert marked_line(js) == 0
    # Sentences go on being made without waiting for playback, to about a minute ahead.
    wait('voice.nexts>=15')
    wait("new Promise(r=>setTimeout(()=>r(true),300))")
    # Four seconds a line: one more is made each time four seconds have been heard.
    assert js('voice.nexts') <= 17 and 56 <= js('voice.players[0].state().remaining') <= 64
    assert js("document.querySelectorAll('.conversation-pdf-player-made > span').length") >= 15
    js(f"{KEY.format('Close reading')}.click()")
    assert js(f"{BAR}.hidden") and js(f"{MARKS}.length") == 0 and js("voice.audio.getAttribute('src')") is None
    assert js(f"{PLAY}.getAttribute('aria-pressed')") == 'false'
    wait('voice.revoked===voice.leases')
    # The pages it opened close with it; pressing Add notes while reading ends it and keeps them.
    assert js(f"document.querySelector('.conversation-pdf-edit').hidden&&{notes}.getAttribute('aria-pressed')") == 'false'
    assert js(saved) != 'none'
    press(js, client, PLAY)
    wait(f"!{BAR}.hidden")
    js(f"{notes}.click()")
    assert js(f"{BAR}.hidden&&!document.querySelector('.conversation-pdf-edit').hidden")
    assert js(f"{notes}.getAttribute('aria-pressed')") == 'true'


LAYOUT = """(()=>{const box=e=>{const r=e.getBoundingClientRect();return [r.left,r.width].map(Math.round)};
  return Object.fromEntries([['roster','.grid > .col.roster'],['orrery','#orrery'],['mail','.grid > .col.mail'],
    ['thread','.conversation-thread'],['pdf','.conversation-preview']]
    .map(([name,at])=>[name,box(document.querySelector(at))]))})()"""
SHOWN = "!document.querySelector('.conversation-pdf-edit').hidden"
NOTES_KEY = "document.querySelector('.conversation-preview-add-pdf-note')"
def test_the_pencil_and_reading_hide_the_list_and_the_diagram_until_closed(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    client.call('Emulation.setDeviceMetricsOverride', width=1440, height=900, deviceScaleFactor=1, mobile=False)
    voiced(js, wait)
    # The diagram is drawn again a moment after the window changes size.
    wait("Math.round(document.querySelector('#orrery').getBoundingClientRect().width)===document.querySelector('#miniGraphViewport').clientWidth")
    before = js(LAYOUT)
    assert before['roster'][1] > 0 and before['mail'][1] > 0
    js(f"{NOTES_KEY}.click()")
    wide = js(LAYOUT)
    # The conversation stands beside the PDF, which keeps two-thirds of the window.
    assert js(SHOWN) and wide['roster'][1] == wide['mail'][1] == 0
    assert wide['thread'][0] >= sum(wide['pdf']) - 1 and 1.8 < wide['pdf'][1] / wide['thread'][1] < 2.2
    js(f"{NOTES_KEY}.click()")
    assert not js(SHOWN) and js(LAYOUT) == before
    start(js, wait, client)
    assert js(LAYOUT) == wide
    js(f"{KEY.format('Close reading')}.click()")
    assert not js(SHOWN) and js(LAYOUT) == before
    # Pages opened for notes before reading stay open for notes.
    js(f"{NOTES_KEY}.click()")
    start(js, wait, client)
    js(f"{KEY.format('Close reading')}.click()")
    assert js(SHOWN) and js(LAYOUT) == wide and js(f"{NOTES_KEY}.getAttribute('aria-pressed')") == 'true'


def test_a_note_written_while_reading_keeps_its_page_open(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    voiced(js, wait)
    before = js(LAYOUT)
    start(js, wait, client)
    drag(1, (800, 1700), (4700, 1700))
    wait(f"!{EDITOR}.hidden")
    js(f"(()=>{{const t={EDITOR}.querySelector('textarea');t.value='Unfinished';t.dispatchEvent(new Event('input',{{bubbles:true}}));}})()")
    js(f"{KEY.format('Close reading')}.click()")
    assert js(f"[{BAR}.hidden,{SHOWN},{EDITOR}.hidden,{EDITOR}.querySelector('textarea').value]") == [True, True, False, 'Unfinished']
    js(f"{NOTES_KEY}.click()")
    assert not js(SHOWN) and js(LAYOUT) == before


def test_pause_speed_skips_and_sentence_keys_move_in_the_audio_itself(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    voiced(js, wait)
    start(js, wait, client)
    wait('voice.nexts>=15')
    state = "voice.players[0].state()"
    js(f"{KEY.format('Pause')}.click()")
    held = js('voice.audio.currentTime')
    assert js('voice.audio.paused') and js(STATUS) == 'Paused.'
    js(f"{KEY.format('Play')}.click()")
    wait('!voice.audio.paused')
    assert js('voice.audio.currentTime') >= held
    js(f"{KEY.format('Pause')}.click()")
    # A speed changes at once and keeps the pitch.
    dial = "document.querySelector('.conversation-pdf-player-speed input')"
    word = "document.querySelector('.conversation-pdf-player-speed .effort-compact-word').textContent"
    assert js(f"[{dial}.getAttribute('aria-label'),{dial}.max,{word}]") == ['Reading speed', '13', '1×']
    js(f"{dial}.value=6;{dial}.dispatchEvent(new Event('input'))")
    assert js('[voice.audio.playbackRate,voice.audio.preservesPitch]') == [2, True] and js(word) == '2×'
    assert js("localStorage.getItem('oc-settings-pdf-speed')") == '2'
    # Ten seconds of the recording, whatever the speed: two and a half lines on.
    before = js(f"{state}.time")
    js(f"{KEY.format('Forward 10 seconds')}.click()")
    wait(f"{state}.clip?.from==={line(1, int((before + 10) // 4))['start']}")
    assert abs(js('voice.audio.currentTime') - (before + 10) % 4) < 0.5
    js(f"{KEY.format('Back 10 seconds')}.click()")
    wait(f"{state}.clip?.from==={line(1, 0)['start']}")
    for name, number in (('Next sentence', 1), ('Next sentence', 2), ('Previous sentence', 1)):
        js(f"{KEY.format(name)}.click()")
        wait(f"{state}.clip?.from==={line(1, number)['start']}")
        wait(f"{MARKS}.length===1")
        assert marked_line(js) == number
    assert js('voice.audio.playbackRate') == 2 and js('voice.opens') == [[1]]
    # The last speed is kept for the next reading; reset returns to 1×.
    js(f"{KEY.format('Close reading')}.click()")
    press(js, client, PLAY)
    wait('voice.players.length===2&&!voice.audio.paused&&voice.audio.currentTime>0')
    assert js('voice.audio.playbackRate') == 2
    js(f"{KEY.format('Reset speed to 1×')}.click()")
    assert js('voice.audio.playbackRate') == 1 and js(word) == '1×'
    # Faster listening makes more ahead: a minute of listening at 16× is all of this paper.
    js(f"{dial}.value=13;{dial}.dispatchEvent(new Event('input'))")
    wait("voice.opens.some(item=>item[0]===3)")


def test_the_filled_keys_keep_a_visible_mark_on_the_light_theme(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    js("OrreryColorTheme.setPreference('light')")
    wait("document.documentElement.dataset.colorTheme==='light'")
    voiced(js, wait)
    start(js, wait, client)
    drag(1, (800, 1300), (4700, 1300))
    wait(f"!{EDITOR}.hidden")
    contrast = """(e=>{const c=new OffscreenCanvas(1,1).getContext('2d'),s=getComputedStyle(e);
      const light=color=>{c.fillStyle=color;c.fillRect(0,0,1,1);const v=[...c.getImageData(0,0,1,1).data].slice(0,3)
        .map(x=>(x/=255)<=.04045?x/12.92:((x+.055)/1.055)**2.4);return .2126*v[0]+.7152*v[1]+.0722*v[2];};
      const [a,b]=[light(s.backgroundColor),light(s.color)].sort((x,y)=>y-x);return Math.round((a+.05)/(b+.05)*100)/100})"""
    keys = {'pause': "document.querySelector('.conversation-pdf-player-toggle')",
            'add note': EDITOR + ".querySelector('.conversation-pdf-region-add')"}
    seen = {}
    for name, key in keys.items():
        for state in ('resting', 'pointed'):
            x, y = js(f"(()=>{{const r={key}.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]}})()") \
                if state == 'pointed' else (2, 2)
            client.call('Input.dispatchMouseEvent', type='mouseMoved', x=x, y=y, button='none')
            wait("new Promise(r=>setTimeout(()=>r(true),350))")
            assert js(key + ".matches(':hover')") == (state == 'pointed')
            seen[name, state] = js(f"{contrast}({key})")
    print('CONTRAST', seen)
    assert min(seen.values()) >= 4.5, seen


def test_the_seek_bar_plays_what_is_made_and_makes_the_rest_from_there(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    voiced(js, wait)
    start(js, wait, client)
    wait('voice.nexts>=15')
    seek = ("{{const r=document.querySelector('.conversation-pdf-player-range');r.value='{}';"
            "r.dispatchEvent(new Event('input'));r.dispatchEvent(new Event('change'));}}")
    state = "voice.players[0].state()"
    # A tenth of the document is inside the sentences already made on page 1.
    js(seek.format(100))
    wait(f"{state}.clip?.from>0")
    assert js('voice.opens') == [[1]] and js(f"{state}.clip?.page") == 1
    # Half way is on page 2, not made yet: it is opened at that sentence.
    js(seek.format(500))
    wait('voice.opens.length===2')
    page, offset, text = js('voice.opens[1]')
    wanted = next(item for item in page_text(2) if item['start'] == offset)
    assert page == 2 and wanted['text'] == text
    wait(f"{PAGE}==='Page 2 of 3'&&{MARKS}.length===1&&{MARKS}[0].closest('[data-page=\"2\"]')!==null")
    # What was made on page 1 is kept.
    opened = js('voice.opens.length')
    js(seek.format(0))
    wait(f"{state}.clip?.page===1&&{state}.clip?.from===0")
    assert js('voice.opens.length') >= opened and not any(item == [1] for item in js('voice.opens')[1:])


def test_reading_turns_the_pages_to_the_end_and_follows_until_scrolled_by_hand(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    voiced(js, wait)
    start(js, wait, client)
    scroller = "document.querySelector('.conversation-pdf-region-scroll')"
    follow = "document.querySelector('.conversation-pdf-player-follow')"
    visible = f"""(()=>{{const m={MARKS}[0].getBoundingClientRect(),s={scroller}.getBoundingClientRect();
      return m.height>0&&m.top>=s.top&&m.bottom<=s.bottom}})()"""
    assert js(f"{follow}.hidden")
    wait('voice.nexts>=15')
    for _ in range(12):
        js(f"{KEY.format('Next sentence')}.click()")
    # The mark of the sentence before stays until the next one plays.
    wait(f"{scroller}.scrollTop>100&&{MARKS}.length===1&&{visible}")
    client.call('Input.dispatchMouseEvent', type='mouseWheel', deltaX=0, deltaY=-2000,
                x=js(f"{scroller}.getBoundingClientRect().left+40"), y=js(f"{scroller}.getBoundingClientRect().top+40"))
    wait(f"!{follow}.hidden")
    # A synthetic wheel sent right after the marker's own scroll may move only a
    # little: once it has settled, the rest of the way is scrolled directly.
    wait("new Promise(r=>setTimeout(()=>r(true),400))")
    js(f"{scroller}.scrollTop=0")
    wait(f"{scroller}.scrollTop===0")
    js(f"{KEY.format('Next sentence')}.click()")
    wait(f"{MARKS}.length===1")
    assert js(f"{scroller}.scrollTop") == 0
    js(f"{follow}.click()")
    wait(visible)
    assert js(f"{follow}.hidden")
    # Each skip past the end waits for the next sentences, through all the pages.
    for _ in range(80):
        if js(STATUS) == 'Reading complete.':
            break
        js("voice.players[0].seekBy(60)")
        wait("new Promise(r=>setTimeout(()=>r(true),60))")
    wait(f"{STATUS}==='Reading complete.'")
    assert js('voice.opens') == [[1], [2], [3]] and js(PAGE) == f'Page {PAGES} of {PAGES}'


def test_reading_starts_from_a_click_or_a_selection_and_notes_work_as_before(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    voiced(js, wait)
    start(js, wait, client)
    state = "voice.players[0].state()"
    wait('voice.nexts>=15')
    # A click on the right column, not yet made, reads that sentence.
    right = line(1, 22)
    x, y = at(1, 6000, 800 + 2 * 400 + 100)
    for kind, held in (('mousePressed', 1), ('mouseReleased', 0)):
        client.call('Input.dispatchMouseEvent', type=kind, x=x, y=y, clickCount=1, button='left', buttons=held)
    wait('voice.opens.length===2')
    assert js('voice.opens[1]') == [1, right['start'], right['text']]
    wait(f"{state}.clip?.from==={right['start']}")
    # Dragging still makes a note, and offers to read from the selection.
    drag(1, (800, 900), (4700, 900))
    wait(f"!{EDITOR}.hidden")
    assert js(f"!{EDITOR}.querySelector('.conversation-pdf-region-read').hidden") and js('voice.opens.length') == 2
    js(f"{EDITOR}.querySelector('textarea').value='直す';{EDITOR}.querySelector('.conversation-pdf-region-add').click()")
    wait("document.querySelectorAll('.conversation-reply-note').length===1")
    drag(1, (800, 1300), (4700, 1300))
    wait(f"!{EDITOR}.hidden")
    js(f"{EDITOR}.querySelector('.conversation-pdf-region-read').click()")
    wait(f"!{EDITOR}.hidden&&{state}.clip?.from==={line(1, 1)['start']}")


def test_an_expired_lease_is_opened_again_where_the_audio_ends(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    voiced(js, wait)
    start(js, wait, client)
    wait('voice.nexts>=15')
    js(f"{KEY.format('Pause')}.click();voice.expired=true")
    made = js('voice.nexts')
    js(f"{KEY.format('Forward 10 seconds')}.click()")
    wait('voice.opens.length===2')
    following = line(1, made)
    assert js('voice.opens[1]') == [1, following['start'], following['text']]
    wait(f'voice.nexts>{made}')


def test_closing_the_preview_ends_the_reading_and_its_audio(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    voiced(js, wait)
    start(js, wait, client)
    js("voice.delay=2000")
    js("document.querySelector('.conversation-preview-close').click()")
    wait("voice.audio.getAttribute('src')===null&&voice.audio.paused")
    wait('voice.revoked===voice.leases&&voice.cancelled>0')


def test_fast_listening_asks_for_up_to_four_sentences_at_once_and_keeps_their_order(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    js("localStorage.setItem('oc-settings-pdf-speed','16')")
    voiced(js, wait)
    press(js, client, PLAY)
    wait(f"{STATUS}==='Reading complete.'||voice.opens.length===3&&voice.nexts===120")
    assert 2 <= js('voice.most') <= 4 and js('voice.opens') == [[1], [2], [3]]
    made = js("voice.players[0].state().buffered.map(item=>[item.page,item.spans[0][0]])")
    assert made == [[page, item['start']] for page in range(1, PAGES + 1) for item in page_text(page)]


def test_ordinary_listening_makes_one_sentence_at_a_time(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    voiced(js, wait)
    start(js, wait, client)
    wait('voice.nexts>=15')
    assert js('[voice.most,voice.refused]') == [1, 0]


def test_sentences_already_made_play_as_one_sound_without_changing_the_source(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    voiced(js, wait)
    start(js, wait, client)
    wait('voice.nexts>=15')
    state = "voice.players[0].state()"
    js(f"{KEY.format('Next sentence')}.click()")
    wait(f"{state}.heard?.spans[0][0]==={line(1, 1)['start']}")
    source = js('voice.audio.src')
    # Ten seconds of listening are joined: three sentences of four seconds.
    wait('voice.audio.duration===12')
    js('voice.audio.currentTime=8.5')
    wait(f"{state}.heard.spans[0][0]==={line(1, 3)['start']}&&{MARKS}.length===1")
    # The marker is repainted at the next tick of the audio.
    third = line(1, 3)['box']
    wait(f"Math.abs(parseFloat({MARKS}[0]?.style.top)-{third[1] / 100})<0.1")
    assert js('voice.audio.src') == source and marked_line(js) == 3


def test_one_overtaken_call_is_asked_again_and_the_calls_stay_parallel(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    js("localStorage.setItem('oc-settings-pdf-speed','16')")
    voiced(js, wait)
    # Call 4 reaches the native side before call 3, while four are under way.
    js("voice.overtake=3")
    press(js, client, PLAY)
    wait(f"{STATUS}==='Reading complete.'||voice.opens.length===3&&voice.nexts===120")
    # Only the calls that had run ahead of call 3 were refused, each of them once.
    refused = js('voice.order')
    assert refused and all(page == 1 and 4 <= index <= 6 for page, index in refused)
    assert len({index for _, index in refused}) == len(refused)
    # And the rest of the page is made several at a time again.
    later = [flying for page, index, flying in js('voice.widths') if page == 1 and index > 10]
    assert max(later) >= 3
    made = js("voice.players[0].state().buffered.map(item=>[item.page,item.spans[0][0]])")
    assert made == [[page, item['start']] for page in range(1, PAGES + 1) for item in page_text(page)]


SEEK = ("{{const r=document.querySelector('.conversation-pdf-player-range');r.value='{}';"
        "r.dispatchEvent(new Event('input'));r.dispatchEvent(new Event('change'));}}")


def test_a_seek_that_answers_late_does_not_override_the_one_after_it(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    js("""(()=>{const proto=OrreryConversationSource.Source.prototype,prior=proto.pathRequest;
      proto.pathRequest=async(path,body,...rest)=>{
        if(body.pdf_page===3)await new Promise(resolve=>setTimeout(resolve,700));
        return prior(path,body,...rest);};})()""")
    voiced(js, wait)
    start(js, wait, client)
    wait('voice.nexts>=15')
    js(SEEK.format(900))
    js(SEEK.format(50))
    wait("new Promise(r=>setTimeout(()=>r(true),1200))")
    assert js('voice.players[0].state().clip.page') == 1 and js(PAGE) == 'Page 1 of 3'
    assert not any(item[0] == 3 for item in js('voice.opens'))


def test_seeking_past_the_last_text_ends_there_and_can_be_played_again(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    js("editPages[2].lines=[]")
    js(FAKE_VOICE.replace('if(page>editPages.length)', "if(page===3)return {kind:'blocked',reason:'empty'};"
                          "if(page>editPages.length)"))
    wait(f"{PLAY}!==null")
    start(js, wait, client)
    wait('voice.nexts>=15')
    js(SEEK.format(1000))
    wait(f"{STATUS}.startsWith('Reading complete.')")
    assert js(PAGE) == 'Page 3 of 3' and js(f"{MARKS}.length") == 0
    press(js, client, KEY.format('Play'))
    wait(f"!voice.audio.paused&&voice.players[0].state().clip?.page===1&&{MARKS}.length===1")
    assert marked_line(js) == 0


TYPE = EDITOR + ".querySelector('textarea')"
CLOSE = "document.querySelector('.conversation-preview-close').click()"
REOPEN = "document.querySelector('.conversation-files .conversation-file').click()"


def write_note(js, wait, drag, comment):
    drag(1, (800, 1300), (4700, 1300))
    wait(f"!{EDITOR}.hidden")
    js(f"{TYPE}.value='{comment}';{TYPE}.dispatchEvent(new Event('input',{{bubbles:true}}))")


def test_read_from_here_keeps_the_note_being_written(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    voiced(js, wait)
    start(js, wait, client)
    wait('voice.nexts>=15')
    write_note(js, wait, drag, '未保存のメモ')
    press(js, client, EDITOR + ".querySelector('.conversation-pdf-region-read')")
    wait(f"voice.players[0].state().clip?.from==={line(1, 1)['start']}")
    assert js(f"[{EDITOR}.hidden,{TYPE}.value]") == [False, '未保存のメモ']
    assert js("document.querySelectorAll('.conversation-pdf-region-highlight').length") >= 1


FILES = "document.querySelectorAll('.conversation-files .conversation-file')"
NOTE_EDITOR = "document.querySelector('.conversation-pdf-region-editor')"


def closed_with_a_draft(js, wait, drag, comment):
    write_note(js, wait, drag, comment)
    js(CLOSE)


def reopened(js, wait):
    js(REOPEN)
    wait("document.querySelector('.conversation-preview-add-pdf-note')!==null")
    wait("new Promise(r=>setTimeout(()=>r(true),250))")


def restored(js, wait):
    reopened(js, wait)
    return js(f"Boolean({NOTE_EDITOR}&&!{NOTE_EDITOR}.hidden)") and js(f"{TYPE}.value")


def edit_a_staged_note(js, wait, drag):
    write_note(js, wait, drag, 'saved')
    add_note(js, wait, 'saved', 1)
    js("document.querySelector('.conversation-reply-chip').click()")
    wait(f"!{EDITOR}.hidden")
    js(f"{TYPE}.value='edited';{TYPE}.dispatchEvent(new Event('input',{{bubbles:true}}))")
    js(CLOSE)
