"""Edit PDF: select text or an area beside the conversation, comment there, send many at once."""
import base64
import json
import struct
import zlib

import pytest

from test_conversation_review_regressions import cockpit, stable_roster

WIDTH, HEIGHT, PAGES = 600, 800, 3


def white_png():
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    rows = (b'\0' + b'\xff' * WIDTH * 3) * HEIGHT
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', WIDTH, HEIGHT, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def page_text(page):
    """Two columns of 20 lines, in the reader's order: all of the left, then the right."""
    lines, start = [], 0
    for side, x0 in (('左', 800), ('右', 5200)):
        for row in range(20):
            text = f'{side}段の{row + 1:02}行目{page}頁の本文。'
            y0 = 800 + row * 400
            step = 4000 // len(text)
            lines.append(dict(text=text, start=start, box=[x0, y0, x0 + step * len(text), y0 + 200],
                              x=[x0 + step * i for i in range(len(text))]))
            start += len(text)
    return lines


def note_pages():
    png = base64.b64encode(white_png()).decode()
    return [dict(ok=True, kind='pdf-page', mime='image/png', data=png, page=page, width=WIDTH, height=HEIGHT,
                 pdf_version='c' * 64, pages=PAGES, lines=page_text(page)) for page in range(1, PAGES + 1)]


@pytest.fixture
def pdf_edit(cockpit):
    js, wait, client, _, enable = cockpit
    client.call('Page.bringToFront')
    # The fixture clears storage in every new document. In the PDF frame, which has
    # the page's origin, that would switch the Reader off at the next roster poll.
    client.call('Page.removeScriptToEvaluateOnNewDocument', identifier=js.storage_bootstrap)
    wait('!document.hidden')
    stable_roster(js)
    enable(count=1)
    js("conversationView.close()")
    js("window.editPages=" + json.dumps(note_pages()))
    js("""(() => {
      rosterAnnotationEpoch++;
      const agent={name:'ReviewFixture',program:'codex',provider:'openai',running:true,
        act_state:'wait',history_binding:'bound',transcript_path:'/fixture/one.jsonl'};
      liveRosterAgents=[agent];currentAgents=[agent];
      sessionGroups.get('ReviewFixture').incarnation='b'.repeat(32);
      window.edit={requests:[],uploads:[],sends:0,agent};
      const prior=window.fetch;
      window.fetch=(input,options)=>{
        const url=new URL(typeof input==='string'?input:input.url,location.href);
        if(url.pathname.startsWith('/telemetry/agents'))return Promise.resolve(Response.json({agents:currentAgents.map(a=>({...a}))}));
        if(url.pathname==='/telemetry/prompt-attachment'){
          edit.uploads.push(JSON.parse(options.body));
          return Promise.resolve(Response.json({ok:true,path:'./.orrery-input-files/'+'a'.repeat(32)+'.txt'}));
        }
        return prior(input,options);
      };
      renderRoster();
      document.addEventListener('oc:prompt-submitted',event=>{if(event.detail.name==='ReviewFixture')edit.sends++;});
      const source=OrreryConversationSource.Source.prototype,media='m'.repeat(32);
      source.read=async()=>({ok:true,agent:'ReviewFixture',mode:'cursor',before:'start',after:'end',
        events:[{id:'pdf',kind:'text',role:'assistant',text:'Paper',
          references:[{id:'a'.repeat(32),label:'paper.pdf',kind:'file'}]}]});
      source.reference=async()=>({ok:true,kind:'pdf',mime:'application/pdf',media,label:'paper.pdf',location:'1'.repeat(64)});
      source.documentMedia=async()=>({url:'/telemetry/conversation/markdown-media?media='+media,mime:'application/pdf'});
      source.pathRequest=async(path,body)=>{
        edit.requests.push(body);
        if(path!=='/telemetry/conversation/markdown-note'||body.media!==media)throw Error('Wrong grant');
        if(body.pdf_version)return {ok:body.pdf_version==='c'.repeat(64)};
        return editPages[body.pdf_page-1];
      };
    })()""")
    js("conversationView.open()")
    wait("document.querySelector('.conversation-files .conversation-file') !== null")
    js("document.querySelector('.conversation-files .conversation-file').click()")
    wait("document.querySelector('.conversation-preview iframe') !== null")

    def mouse(kind, x, y, down=True):
        client.call('Input.dispatchMouseEvent', type=kind, x=x, y=y, clickCount=1,
                    button='left', buttons=1 if down else 0)

    def at(page, x, y):
        """Viewport position of a page point in 0..10000 units."""
        spot = js(f"""(() => {{
          const r=document.querySelector('.conversation-pdf-region-surface[data-page="{page}"]').getBoundingClientRect();
          return [r.left+r.width*{x}/10000,r.top+r.height*{y}/10000];
        }})()""")
        return spot

    def drag(page, start, end):
        mouse('mousePressed', *at(page, *start))
        mouse('mouseMoved', *at(page, *[(a + b) / 2 for a, b in zip(start, end)]))
        mouse('mouseMoved', *at(page, *end))
        mouse('mouseReleased', *at(page, *end), down=False)

    js("document.querySelector('.conversation-preview-add-pdf-note').click()")
    wait("document.querySelectorAll('.conversation-pdf-region-surface').length===" + str(PAGES))
    wait("document.querySelector('[data-page=\"1\"] img').naturalWidth===" + str(WIDTH))
    js("edit.frame=document.querySelector('.conversation-preview iframe')")
    yield js, wait, client, drag, at


EDITOR = "document.querySelector('.conversation-pdf-region-editor')"
NOTES = "document.querySelectorAll('.conversation-reply-note').length"


def add_note(js, wait, comment, count):
    js(f"{EDITOR}.querySelector('textarea').value={json.dumps(comment)};"
       f"{EDITOR}.querySelector('.conversation-pdf-region-add').click()")
    wait(f"{NOTES}==={count}")


def send(js, wait, count):
    """Send with the ordinary button; return what the test agent receives."""
    uploads = js('edit.uploads.length')
    wait('!promptSendBtn.disabled && !document.hidden')
    js('promptSendBtn.click()')
    wait(f'!promptBusy && edit.sends==={count}')
    wait("document.querySelector('.conversation-reply-reference').hidden&&!readerReply.hasReference")
    packets = js("packets.filter(p=>p.type==='submit-prompt').map(p=>p.data)")
    assert len(packets) == count
    if js('edit.uploads.length') > uploads:
        return base64.b64decode(js('edit.uploads.at(-1).data')).decode().split('\n')
    return packets[-1].replace(' | ', '\n').replace(': Heading: ', ':\nHeading: ').split('\n')


def notes_in(lines):
    return [tuple(json.loads(line.split(': ', 1)[1]) for line in lines[i + 1:i + 4])
            for i, line in enumerate(lines) if line.startswith('Note ')]


def view_state(js):
    return js("""(() => {
      const scroller=document.querySelector('.conversation-pdf-region-scroll');
      return {frame:edit.frame.isConnected&&document.querySelector('.conversation-preview iframe')===edit.frame,
        open:!document.querySelector('.conversation-pdf-edit').hidden&&!document.querySelector('.conversation-preview').hidden,
        zoom:document.querySelector('.conversation-pdf-region-pages').style.width,top:scroller.scrollTop,
        pressed:document.querySelector('.conversation-preview-add-pdf-note').getAttribute('aria-pressed')};
    })()""")


def test_the_pencil_hides_the_agent_list_and_the_diagram_and_gives_them_back(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    widths = ("['.col.roster','.col.term','.col.mail'].map(at=>"
              "Math.round(document.querySelector('.grid '+at).getBoundingClientRect().width))")
    pencil = "document.querySelector('.conversation-preview-add-pdf-note').click()"
    client.call('Emulation.setDeviceMetricsOverride', width=1440, height=900, deviceScaleFactor=1, mobile=False)
    notes = js(widths)
    assert notes[0] == notes[2] == 0 and notes[1] > 0
    js(pencil)
    assert min(js(widths)) > 0
    js(pencil)
    assert js(widths) == notes


def test_select_text_comment_above_it_and_send_twice_without_losing_the_page(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    layout = js("""(() => {
      const chat=document.querySelector('.conversation-panel:not([hidden]) .conversation-thread').getBoundingClientRect();
      const pdf=document.querySelector('.conversation-preview').getBoundingClientRect();
      return pdf.width/chat.width;
    })()""")
    assert 1.8 < layout < 2.2
    js("document.querySelector('[aria-label=\"Zoom in\"]').click();"
       "document.querySelector('.conversation-pdf-region-scroll').scrollTop=60")
    # The end of the left column continues at the top of the right one.
    drag(1, (800, 1700), (4700, 1700))
    wait(f"!{EDITOR}.hidden && {EDITOR}.style.visibility==='visible'")
    box = js(f"(()=>{{const r={EDITOR}.getBoundingClientRect();return [r.bottom,document.activeElement===({EDITOR}).querySelector('textarea')]}})()")
    line_top = at(1, 0, 1600)[1]
    assert line_top - 30 < box[0] <= line_top + 1 and box[1]
    before = view_state(js)
    assert before['zoom'] == '125%' and before['pressed'] == 'true' and before['frame']
    add_note(js, wait, '短く書き直す', 1)
    first = notes_in(send(js, wait, 1))
    assert first == [('PDF text · page 1 · TeX location unverified', '左段の03行目1頁の本文。', '短く書き直す')]
    assert view_state(js) == before
    # Again on the same open page, this time a drawn figure area.
    drag(1, (5200, 650), (9000, 2400))
    wait(f"!{EDITOR}.hidden")
    add_note(js, wait, '図を大きくする', 1)
    second = notes_in(send(js, wait, 2))
    assert len(second) == 1 and second[0][0].startswith('PDF area · page 1') and second[0][2] == '図を大きくする'
    assert 'x0,y0,x1,y1=52' in second[0][1]
    after = view_state(js)
    assert after == before
    # Leaving Edit shows the PDF view that stayed loaded; returning keeps place and zoom.
    toggle = "document.querySelector('.conversation-preview-add-pdf-note').click()"
    js(toggle)
    assert js("getComputedStyle(edit.frame).visibility") == 'visible' and not view_state(js)['open']
    js(toggle)
    wait("!document.querySelector('.conversation-pdf-edit').hidden")
    assert view_state(js)['zoom'] == '125%'


def test_numbered_notes_stay_on_the_page_and_open_to_edit_or_remove(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    tags = """[...document.querySelectorAll('button.conversation-pdf-region-tag')].map(tag=>{
      const r=tag.getBoundingClientRect(),page=tag.closest('.conversation-pdf-region-surface').getBoundingClientRect();
      return [tag.textContent,Math.round((r.left-page.left)/page.width*100),Math.round((r.bottom-page.top)/page.height*100)];})"""
    chips = "[...document.querySelectorAll('.conversation-reply-chip')].map(c=>c.textContent)"
    for i, row in enumerate((0, 2)):
        drag(1, (800, 900 + row * 400), (4700, 900 + row * 400))
        wait(f"!{EDITOR}.hidden")
        assert js("document.querySelector('span.conversation-pdf-region-tag').textContent") == str(i + 1)
        add_note(js, wait, f'指示{i + 1}', i + 1)
    # The number sits at the end of its text, on the line's upper edge.
    assert js(tags) == [['1', 48, 8], ['2', 48, 16]]
    assert js(chips) == ['1 · 左段の01行目1頁の本文。', '2 · 左段の03行目1頁の本文。']
    assert js("getComputedStyle(document.querySelector('.conversation-reply-note textarea')).display") == 'none'
    # An empty comment is not added; Escape drops the selection.
    drag(1, (5200, 900), (9400, 900))
    wait(f"!{EDITOR}.hidden")
    js(f"{EDITOR}.querySelector('.conversation-pdf-region-add').click()")
    assert js(NOTES) == 2 and not js(f"{EDITOR}.hidden")
    js(f"{EDITOR}.querySelector('.conversation-pdf-region-cancel-note').click()")
    # Its number opens the note; Enter saves the new comment.
    x, y = js("(()=>{const r=document.querySelectorAll('button.conversation-pdf-region-tag')[1].getBoundingClientRect();"
              "return [r.left+r.width/2,r.top+r.height/2]})()")
    for kind, held in (('mousePressed', 1), ('mouseReleased', 0)):
        client.call('Input.dispatchMouseEvent', type=kind, x=x, y=y, clickCount=1, button='left', buttons=held)
    wait(f"!{EDITOR}.hidden")
    assert js(f"{EDITOR}.querySelector('textarea').value") == '指示2'
    js(f"{EDITOR}.querySelector('textarea').value='直した指示'")
    client.call('Input.dispatchKeyEvent', type='keyDown', key='Enter', code='Enter', windowsVirtualKeyCode=13)
    wait(f"{EDITOR}.hidden")
    # A chip opens its note too. Removing the first renumbers the rest.
    js("document.querySelector('.conversation-reply-chip').click()")
    wait(f"!{EDITOR}.hidden")
    js(f"{EDITOR}.querySelector('.conversation-pdf-region-remove-note').click()")
    wait(f"{NOTES}===1")
    assert js(tags) == [['1', 48, 16]]
    assert notes_in(send(js, wait, 1)) == [
        ('PDF text · page 1 · TeX location unverified', '左段の03行目1頁の本文。', '直した指示')]
    assert js(tags) == [] and js("document.querySelectorAll('.conversation-pdf-region-highlight').length") == 0


@pytest.mark.parametrize('reopened', [False, True])
def test_a_chip_opens_its_note_on_the_page_while_the_pages_are_closed(pdf_edit, reopened):
    js, wait, client, drag, at = pdf_edit
    pencil = "document.querySelector('.conversation-preview-add-pdf-note')"
    chip = "document.querySelectorAll('.conversation-reply-chip')[1]"
    short = "document.querySelectorAll('.conversation-reply-note-chip').length===2"
    for i, page in enumerate((1, 2)):
        js(f"document.querySelector('.conversation-pdf-region-scroll').scrollTop=document.querySelector('[data-page=\"{page}\"]').offsetTop")
        wait(f"document.querySelector('[data-page=\"{page}\"] img').naturalWidth===" + str(WIDTH))
        drag(page, (800, 1700), (4700, 1700))
        wait(f"!{EDITOR}.hidden")
        add_note(js, wait, f'指示{i + 1}', i + 1)
    if reopened:   # The same PDF opened again, its pages not opened yet.
        js("document.querySelector('.conversation-preview-close').click()")
        # Without the PDF the note opens above the reply box, as before.
        js(f"{chip}.click()")
        wait(f"!({short})")
        js(f"{chip}.click()")
        wait(short)
        js("document.querySelector('.conversation-files .conversation-file').click()")
        wait(f"{pencil}!==null")
    else:
        js(f"{pencil}.click()")
    assert js("document.querySelector('.conversation-pdf-edit').hidden") is True
    js(f"{chip}.click()")
    wait(f"{EDITOR}&&!{EDITOR}.hidden&&{EDITOR}.style.visibility==='visible'")
    assert js(f"[{EDITOR}.querySelector('textarea').value,{short},{pencil}.getAttribute('aria-pressed')]") == ['指示2', True, 'true']
    js(f"{EDITOR}.querySelector('textarea').value='直した指示'")
    js(f"{EDITOR}.querySelector('.conversation-pdf-region-add').click()")
    assert [note[2] for note in notes_in(send(js, wait, 1))] == ['指示1', '直した指示']


def test_a_selection_across_columns_is_quoted_and_read_in_reading_order(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    js("document.querySelector('[data-page=\"1\"]').parentElement.style.width='50%'")
    drag(1, (700, 8500), (9400, 900))
    wait(f"!{EDITOR}.hidden")
    add_note(js, wait, 'つなぐ', 1)
    note = notes_in(send(js, wait, 1))[0]
    assert note[1] == '左段の20行目1頁の本文。右段の01行目1頁の本文。'


def test_one_hundred_and_twenty_text_notes_are_sent_together_and_leave_nothing_behind(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    expected = []
    for i in range(120):
        row = i % 3
        y = 900 + row * 400
        drag(1, (800, y), (4700, y))
        wait(f"!{EDITOR}.hidden")
        comment = f'指示 {i + 1}'
        add_note(js, wait, comment, i + 1)
        expected.append((f'左段の{row + 1:02}行目1頁の本文。', comment))
    sent = notes_in(send(js, wait, 1))
    assert [(quote, comment) for _, quote, comment in sent] == expected
    assert view_state(js)['open'] and view_state(js)['frame']
    assert js(NOTES) == 0


def test_the_257th_note_is_refused_and_nothing_written_is_lost(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    js("""(() => {const real=readerReply;
      readerReply=Object.create(real,{add:{value:(value,...rest)=>{window.staged=value;return real.add(value,...rest);}}});})()""")
    drag(1, (800, 900), (4700, 900))
    wait(f"!{EDITOR}.hidden")
    add_note(js, wait, '指示 1', 1)
    # The next ones go straight to the reply box: selecting each on the page would take half a minute.
    assert js("""(() => {for(let i=2;i<=256;i++)
      if(readerReply.add({...staged,text:'引用 '+i,comment:'指示 '+i},()=>{},{append:true})!==true)return i;})()""") is None
    draft = '[readerReply.version,JSON.stringify(readerReply.document)]'
    before = js(draft)
    drag(1, (800, 1300), (4700, 1300))
    wait(f"!{EDITOR}.hidden")
    js(f"{EDITOR}.querySelector('textarea').value='指示 257';{EDITOR}.querySelector('.conversation-pdf-region-add').click()")
    wait("toastEl.textContent==='Select up to 256 document notes.'")
    assert js(draft) == before and js(NOTES) == 256
    assert js(f"!{EDITOR}.hidden&&{EDITOR}.querySelector('textarea').value") == '指示 257'


@pytest.mark.parametrize('replaced', ['saved-file', 'open-pdf'])
def test_a_note_is_not_sent_once_its_pdf_was_replaced(pdf_edit, replaced):
    js, wait, client, drag, at = pdf_edit
    drag(1, (800, 900), (4700, 900))
    wait(f"!{EDITOR}.hidden")
    add_note(js, wait, 'ここを直す', 1)
    wait('!promptSendBtn.disabled && !document.hidden')
    if replaced == 'saved-file':
        js("""(() => {const s=OrreryConversationSource.Source.prototype,ask=s.pathRequest;window.putBack=()=>{s.pathRequest=ask;};
          s.pathRequest=async(path,body)=>body.pdf_version?{ok:false}:ask(path,body);})()""")
        told = 'The PDF version or original terminal could not be verified. Draft kept.'
    else:
        js("""(() => {const src=edit.frame.getAttribute('src');window.putBack=()=>{edit.frame.setAttribute('src',src);};
          edit.frame.setAttribute('src',src.replace('m'.repeat(32),'x'.repeat(32)));})()""")
        told = 'Reference belongs to ReviewFixture'
    js('promptSendBtn.click()')
    wait(f'!promptBusy&&toastEl.textContent.includes({json.dumps(told)})')
    assert js("edit.sends===0&&!packets.some(packet=>packet.type==='submit-prompt')")
    assert js('readerReply.document.quotes.map(note=>note.comment)') == ['ここを直す']
    js('putBack()')
    assert [comment for *_, comment in notes_in(send(js, wait, 1))] == ['ここを直す']


def test_an_unfinished_comment_survives_a_hidden_window(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    drag(1, (800, 900), (4700, 900))
    wait(f"!{EDITOR}.hidden")
    js(f"{EDITOR}.querySelector('textarea').value='途中'")
    js("""(() => {
      Object.defineProperty(document,'hidden',{configurable:true,get:()=>true});
      document.dispatchEvent(new Event('visibilitychange'));
      delete document.hidden;document.dispatchEvent(new Event('visibilitychange'));
    })()""")
    assert js(f"!{EDITOR}.hidden&&{EDITOR}.querySelector('textarea').value") == '途中'
    add_note(js, wait, '途中から続き', 1)


def test_the_pages_have_no_tool_row_and_a_drag_from_blank_paper_draws_an_area(pdf_edit):
    js, wait, client, drag, at = pdf_edit
    form = "document.querySelector('.conversation-pdf-edit')"
    assert js(f"[...{form}.children].map(node=>node.tagName)") == ['SECTION']
    assert js("getComputedStyle(document.querySelector('.conversation-pdf-region-status')).display") == 'none'
    float_ = "document.querySelector('.conversation-pdf-region-float')"
    assert js(f"{float_}.innerText.replace(/\\s+/g,' ').trim()") == '/ 3 − 100% +'
    zoom = "document.querySelector('[aria-label=\"Reset zoom\"]').textContent"
    seen = []
    while not js("document.querySelector('[aria-label=\"Zoom in\"]').disabled"):
        js("document.querySelector('[aria-label=\"Zoom in\"]').click()")
        seen.append(js(zoom))
    assert seen == ['125%', '150%', '200%', '300%']
    js("document.querySelector('[aria-label=\"Reset zoom\"]').click()")
    assert js(zoom) == '100%'
    drag(1, (5200, 650), (9000, 2400))
    wait(f"!{EDITOR}.hidden")
    assert js("document.querySelectorAll('.conversation-pdf-region-marker').length") == 1


def test_without_text_positions_the_page_says_so_and_areas_still_work(pdf_edit):
    """The text reader is an optional part of the Mac app; a page then has a picture only."""
    js, wait, client, drag, at = pdf_edit
    js("editPages=editPages.map(page=>({...page,pages:null,lines:[]}));"
       "document.querySelector('.conversation-preview-close').click();"
       "document.querySelector('.conversation-files .conversation-file').click()")
    wait("document.querySelector('.conversation-preview-add-pdf-note')!==null")
    js("document.querySelector('.conversation-preview-add-pdf-note').click()")
    wait("document.querySelector('[data-page=\"1\"] img')?.naturalWidth===" + str(WIDTH))
    status = "document.querySelector('.conversation-pdf-region-status')"
    wait(f"{status}.textContent!==''")
    assert js(f"{status}.textContent") == 'The text of this page could not be read, so it cannot be selected. You can still draw an area to add a note.'
    assert js(f"getComputedStyle({status}).display") != 'none'
    drag(1, (800, 900), (4700, 1700))
    wait(f"!{EDITOR}.hidden")
    add_note(js, wait, '図の指示', 1)
    sent = '\n'.join(send(js, wait, 1))
    assert '図の指示' in sent and 'page 1' in sent.lower()


CLOSE = "document.querySelector('.conversation-preview-close').click();"
CHIP = "document.querySelector('.conversation-files .conversation-file').click()"


def go_to(js, number):
    js("(()=>{const page=document.querySelector('.conversation-pdf-region-pageno input');"
       f"page.value='{number}';page.dispatchEvent(new Event('change',{{bubbles:true}}));}})()")


def test_a_typed_page_shows_when_the_page_count_is_unknown(pdf_edit):
    """Without the text reader only one page stands in the view at a time."""
    js, wait, client, drag, at = pdf_edit
    js("editPages=editPages.map(page=>({...page,pages:null,lines:[]}));" + CLOSE + CHIP)
    wait("document.querySelector('.conversation-preview-add-pdf-note')!==null")
    js("document.querySelector('.conversation-preview-add-pdf-note').click()")
    wait("document.querySelector('.conversation-pdf-region-surface[data-page=\"1\"] img')?.naturalWidth>0")
    go_to(js, 2)
    wait("document.querySelector('.conversation-pdf-region-surface[data-page=\"2\"] img')?.naturalWidth>0")
    # A page that could not be read can be asked for again.
    js("window.pages=editPages;editPages=[]")
    go_to(js, 1)
    wait("document.querySelector('.conversation-pdf-region-status').textContent.startsWith('PDF pages are unavailable')")
    js("editPages=pages;document.querySelector('.conversation-preview-add-pdf-note').click();"
       "document.querySelector('.conversation-preview-add-pdf-note').click()")
    wait("document.querySelector('.conversation-pdf-region-surface[data-page=\"1\"] img')?.naturalWidth>0")


def test_reading_goes_on_behind_another_window_and_ends_with_the_reader(pdf_edit):
    """The voice is a stand-in; the app test covers the native one."""
    js, wait, client, drag, at = pdf_edit
    js("""(() => {
      edit.reads=[];
      const lease={current:()=>true,createPlayer:rate=>({newRun(){},listen(){},release(){},resume(){},stop(){},
          complete(){edit.completed=true;},
          state:()=>({clip:null,time:0,paused:false,waiting:true,rate,ended:false,made:true,complete:false,
            first:null,last:null,buffered:[]})}),
        readDocument:options=>new Promise(resolve=>{
          edit.reads.push(options.start);edit.signal=options.signal;options.onPreparing({page:options.start.page,pageCount:3});
          options.signal.addEventListener('abort',()=>resolve({status:'stopped'}));})};
      Object.defineProperty(paperReaderSpeech,'ready',{configurable:true,value:true});
      paperReaderSpeech.prepareRecorded=async()=>({preview:{ok:true,kind:'pdf',mime:'application/pdf',media:'m'.repeat(32),label:'paper.pdf'}});
      paperReaderSpeech.openView=async()=>true;paperReaderSpeech.leaseForView=()=>lease;
      document.querySelector('.conversation-preview-close').click();
      document.querySelector('.conversation-files .conversation-file').click();
    })()""")
    read = "document.querySelector('.conversation-preview-pdf-speech')"
    # The state is told in the playback bar, not above the preview.
    status = "document.querySelector('[aria-label=\"PDF reading\"] [role=status]').textContent"
    wait(f"{read}!==null")
    js(f"{read}.click()")
    wait("edit.reads.length===1")
    assert js("edit.reads[0]") == dict(page=1) and js(status) == 'Preparing page 1…'
    js("""window.cover=value=>{
      Object.defineProperty(document,'hidden',{configurable:true,get:()=>value});
      document.dispatchEvent(new Event('visibilitychange'));};cover(true)""")
    assert js("edit.signal.aborted") is False
    js("cover(false)")
    # The same key closes the reading and the pages it opened. With the pages open for
    # notes, a selection says where to start again.
    js(f"{read}.click()")
    assert js("edit.signal.aborted&&document.querySelector('.conversation-pdf-edit').hidden") is True
    js("document.querySelector('.conversation-preview-add-pdf-note').click()")
    wait("document.querySelector('[data-page=\"1\"] img')?.naturalWidth>0")
    drag(1, (5200, 900), (9400, 900))
    wait(f"!{EDITOR}.hidden")
    js(f"{read}.click()")
    wait("edit.reads.length===2")
    first_right = page_text(1)[20]
    assert js("edit.reads[1]") == dict(page=1, at=first_right['start'], text=first_right['text'])
    js("conversationView.close()")
    assert js("edit.signal.aborted") is True
