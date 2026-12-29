"""A pinned PDF that was renamed or rebuilt, or that a note links to; generated data only."""
import base64
import json

import pytest

from test_conversation_file_pin_browser import reader
from test_conversation_pdf_page import small_pdf
from test_conversation_review_regressions import cockpit

BAR = "document.querySelector('.conversation-file-pin')"
NAME = BAR + ".querySelector('span').textContent"
STATUS = BAR + ".querySelector('[role=status]').textContent"
CHOICE = '.conversation-file-pin-choices button'
CHOICES = f"[...document.querySelectorAll('{CHOICE}')].map(item=>item.textContent)"
PRESSED = "document.querySelector('.conversation-file-pin-action')?.getAttribute('aria-pressed')"
STORED = "JSON.parse(localStorage.getItem('oc-pinned-file:'+files.scope))?.[0]"
PDF = "document.querySelector('.conversation-preview-content > .conversation-markdown-pdf')!==null"
CLOSED = "document.querySelector('.conversation-preview').hidden"
LABELS = "[...document.querySelectorAll('.conversation-preview-head .oc-tray > button')].map(b=>b.getAttribute('aria-label'))"
OPEN = '.conversation-file-pin button'
CONTENTS = '2' * 64
MISSING = 'The pinned PDF could not be opened. It may have been moved, renamed or deleted.'
NONE_SAME = ' No PDF with the same contents was found, so none was opened.'
SEVERAL = ' More than one PDF has the same contents, so none was opened.'
CHOOSE = ' Choose the PDF to pin instead, from those this conversation showed'
ADVICE = ' Open the PDF again and pin it, or unpin this one.'
RETURNED = ('The pinned PDF was renamed, and a file with its old name exists again. It may be a different PDF, '
            'so it was not opened. Choose it to pin it instead:')
FOUND = ("files.folder={state:'found',ref:'z'.repeat(32),label:'[A] - Final.pdf',location:'9'.repeat(64),"
         "contents:'2'.repeat(64)}")
# Another build takes the old name, so the recorded file opens again with other contents.
RETURN = f"files.missing=[];files.contents['P'.repeat(32)]='{'7' * 64}';files.opened=[]"


@pytest.fixture
def pdf_reader(cockpit):
    """`show` adds a PDF to a later message; `files.folder` is the server's answer about the folder."""
    js, wait = reader(cockpit)
    # Notes and reading aloud, as in the Mac app.
    js("(async()=>{await hostPlatformReady;hostPlatform={...hostPlatform,host:'mac'};})()")
    js(f"""conversationView.close();sessionGroups.get('ReviewFixture').incarnation='b'.repeat(32);
      files.media=URL.createObjectURL(new Blob([Uint8Array.from(atob('{base64.b64encode(small_pdf()).decode()}'),
        c=>c.charCodeAt(0))],{{type:'application/pdf'}}))""")
    js(r"""(() => {
      const source=files.source,read=source.read;
      files.row.references=[{label:'paper.pdf',id:'P'.repeat(32),kind:'file',file_pin_key:'b'.repeat(64),
        pdf_location:'a'.repeat(64),pdf_folder:'d'.repeat(64)}];
      Object.assign(files,{later:[],missing:[],asked:[],queries:[],contents:{},folder:{state:'none',contents:'2'.repeat(64)}});
      window.show=(n,label,contents,folder='d')=>{
        const id=String(n).repeat(32);files.contents[id]=contents;
        files.later.push({id:String(200+n),role:'assistant',kind:'text',text:'Shown '+n,references:[{label,id,kind:'file',
          file_pin_key:String(n).repeat(64),pdf_location:String(n).repeat(64),pdf_folder:folder.repeat(64)}]});
      };
      source.read=async function(name,options){
        const place=files.later.find(row=>options.after===files.prefix+':'+row.id);
        if(place)return files.page([place]);
        if(options.limit!==200)return read.call(this,name,options);
        files.queries.push(options.before);
        // Far away, the pinned message is never among the pages.
        return files.far?{...files.page(files.queries.length>1?[]:files.later),has_older:true,before:files.prefix+':'+files.queries.length}:
          files.page([files.row,...files.later,files.tail]);
      };
      source.reference=async id=>{
        if(files.missing.includes(id))throw Object.assign(new Error('This file could not be opened.'),{code:'preview_unavailable'});
        files.opened.push(id);
        return {kind:'pdf',mime:'application/pdf',media:id,label:'paper.pdf',pdf_contents:files.contents[id]};
      };
      source.pinnedPdf=async id=>{
        files.asked.push(id);if(files.held)await new Promise(done=>files.finish=done);
        if(!files.missing.includes(id))throw Object.assign(new Error('changed'),{code:'preview_changed'});
        return files.folder;
      };
      source.documentMedia=async()=>({url:files.media,mime:'application/pdf'});
      conversationView.open();
    })()""")
    wait("document.querySelector('.conversation-files .conversation-file')?.textContent.includes('paper.pdf')")
    yield js, wait
    js('URL.revokeObjectURL(files.media)')


def pin(js, wait, place='button:first-child'):
    wait(PDF + '&&' + PRESSED + "==='false'")
    js.press('.conversation-file-pin-action')
    # A PDF that a note leads to has only the conversation as its place.
    if js("!!document.querySelector('.file-pin-menu:popover-open')"):
        js.press('.file-pin-menu:popover-open ' + place)
    wait(PRESSED + "==='true'")


@pytest.fixture
def gone(pdf_reader):
    """The pinned PDF is no longer at its recorded place."""
    js, wait = pdf_reader
    js("document.querySelector('.conversation-files .conversation-file').click()")
    pin(js, wait)
    js.press('.conversation-preview-close')
    js("files.missing.push('P'.repeat(32));files.opened=[]")
    return js, wait


def test_a_renamed_pdf_opens_by_its_contents_and_keeps_the_pin(gone):
    js, wait = gone
    js(FOUND)
    js.press(OPEN)
    wait(PDF)
    wait(STATUS + "==='The pinned PDF is now named [A] - Final.pdf.'")
    assert js('[files.asked,files.opened,files.queries]') == [['P' * 32], ['z' * 32], []]
    assert js(NAME) == js("document.querySelector('.conversation-preview-title').textContent") == '[A] - Final.pdf'
    # Its message still names the old file, so the pin stays with that message.
    assert js(STORED) == {'row': '120', 'key': 'b' * 64, 'label': '[A] - Final.pdf'}
    assert js(PRESSED) == 'true' and js(CHOICES) == []
    js("promptInput.value='Is this right?'")
    js.press('.conversation-preview-reply')
    assert js('readerReply.compose(promptInput.value)') == (
        'Reference: ReviewFixture · assistant\nRecorded message: 120\n> [A] - Final.pdf\n\nIs this right?')
    assert not js("packets.some(p=>p.type==='submit-prompt')")


def test_an_old_name_used_again_is_never_opened_without_a_choice(gone):
    js, wait = gone
    js(FOUND)
    js.press(OPEN)
    wait(PDF)
    js.press('.conversation-preview-close')
    js(RETURN)
    js.press(OPEN)
    wait(CHOICES + '.length>0')
    assert js(CHOICES) == ['paper.pdf'] and js(STATUS) == RETURNED
    # Opening it would make the server look for its contents from then on.
    assert js('files.opened') == [] and js(CLOSED) and js(NAME) == '[A] - Final.pdf'
    js.press(CHOICE)
    wait(PDF)
    wait(STATUS + "==='PDF pinned.'")
    assert js(STORED) == {'row': '120', 'key': 'b' * 64, 'label': 'paper.pdf'}
    assert js(CHOICES) == [] and js(NAME) == 'paper.pdf'


def test_an_expired_link_to_the_renamed_pdf_never_leads_to_its_old_name(gone):
    js, wait = gone
    js(FOUND + ''';const read=files.source.reference;files.source.reference=async id=>{
        if(id[0]!=='z')return read(id);
        files.missing=[];throw Object.assign(new Error('expired'),{code:'reference_expired'});}''')
    js.press(OPEN)
    wait("document.querySelector('.conversation-preview-content')?.textContent==='expired'")
    assert js('files.opened') == []


def test_a_rebuilt_pdf_is_never_opened_without_a_choice(gone):
    js, wait = gone
    js(f"show(3,'[A] - Final.pdf','{'7' * 64}');show(4,'elsewhere.pdf','{'8' * 64}','e');show(5,'gone.pdf','');"
       "files.missing.push('5'.repeat(32))")
    before = js(STORED)
    js.press(OPEN)
    wait(CHOICES + '.length>0')
    # Only a PDF of the same folder that still opens is offered.
    assert js(CHOICES) == ['[A] - Final.pdf'] and js(STATUS) == MISSING + NONE_SAME + CHOOSE + ':'
    assert js(CLOSED) and js(STORED) == before
    js.press(CHOICE)
    wait(PDF)
    wait(STATUS + "==='PDF pinned.'")
    assert js(STORED) == {'row': '203', 'key': '3' * 64, 'label': '[A] - Final.pdf'}
    assert js(CHOICES) == [] and js(NAME) == '[A] - Final.pdf'


def test_other_folders_and_office_files_are_never_read(gone):
    js, wait = gone
    js(f"show(3,'copy.pdf','{CONTENTS}','e');show(4,'draft.docx','{CONTENTS}');show(5,'deck.pptx','{CONTENTS}')")
    before = js(STORED)
    js.press(OPEN)
    wait(STATUS + "!==''")
    assert js(STATUS) == MISSING + NONE_SAME + ADVICE
    assert js('files.opened') == js(CHOICES) == [] and js(CLOSED) and js(STORED) == before


@pytest.mark.parametrize('case', ['two-copies', 'folder-limit', 'conversation-limit'])
def test_a_copy_is_only_offered_when_it_may_not_be_the_only_one(gone, case):
    js, wait = gone
    js(f"show(3,'one.pdf','{CONTENTS}');show(4,'other.pdf','{'7' * 64}')")
    js({'two-copies': f"show(5,'two.pdf','{CONTENTS}');files.folder.state='several'",
        'folder-limit': "files.folder.state='limit'", 'conversation-limit': 'files.far=true'}[case])
    before = js(STORED)
    js.press(OPEN)
    wait(CHOICES + '.length>0')
    assert js(CHOICES) == (['two.pdf', 'one.pdf'] if case == 'two-copies' else ['one.pdf'])
    why = {'two-copies': SEVERAL, 'folder-limit': '', 'conversation-limit': NONE_SAME}[case]
    assert js(STATUS) == MISSING + why + CHOOSE + (' recently:' if case == 'conversation-limit' else ':')
    assert js(CLOSED) and js(STORED) == before
    assert js('files.queries.length') == (8 if case == 'conversation-limit' else 1)
    js.press('.conversation-file-pin button[aria-label="Unpin file"]')
    assert js(BAR) is None and js(CHOICES) == [] and js(STORED) is None


def test_nothing_is_offered_when_the_old_contents_are_unknown(gone):
    js, wait = gone
    js(f"files.folder={{state:'unknown',contents:''}};show(3,'[A] - Final.pdf','{CONTENTS}')")
    js.press(OPEN)
    wait(STATUS + "!==''")
    assert js(STATUS) == MISSING + ADVICE
    assert js('files.opened') == js('files.queries') == js(CHOICES) == [] and js(CLOSED)


def test_a_search_that_ends_in_another_conversation_opens_nothing(gone):
    js, wait = gone
    js("files.folder={state:'found',ref:'z'.repeat(32),label:'renamed.pdf',location:'9'.repeat(64)};files.held=true")
    before = js(STORED)
    js.press(OPEN)
    wait("typeof files.finish==='function'")
    js("""conversationView.close();files.scope='f'.repeat(64);files.row.text='Other session.';
        conversationView.open();files.finish()""")
    wait("document.querySelector('.conversation-events').textContent.includes('Other session.')")
    assert js(BAR) is None and js(CLOSED) and js('files.opened') == [] and js(STORED) is None
    js("conversationView.close();files.scope='a'.repeat(64);conversationView.open()")
    wait('!!' + BAR)
    assert js(STORED) == before


def hide_locations(js, wait):
    js("""localStorage.setItem('orrery.demo-mode.v1','1');localStorage.setItem('orrery.demo-mask-locations.v1','1');
        const real=window.fetch;window.fetch=(url,options)=>url==='/telemetry/identity'
          ?Promise.resolve(Response.json({hosts:['fixture-host']})):real(url,options);
        document.head.append(Object.assign(document.createElement('script'),{src:'demo_mode.js'}));""")
    wait('OrreryDemo.on&&OrreryDemo.known')


def test_hiding_locations_also_hides_the_offered_and_the_new_name(gone):
    js, wait = gone
    hide_locations(js, wait)
    js(f"show(3,'Final.pdf','{'7' * 64}')")
    js.press(OPEN)
    wait(f"document.querySelector('{CHOICE}')?.title==='[path]'")
    js("files.folder={state:'found',ref:'z'.repeat(32),label:'Final.pdf',location:'9'.repeat(64),contents:'2'.repeat(64)}")
    js.press(OPEN)
    wait(STATUS + "==='The pinned PDF is now named [path].'")


def test_names_shown_before_locations_are_hidden_are_hidden_too(pdf_reader):
    js, wait = pdf_reader
    js("document.querySelector('.conversation-files .conversation-file').click()")
    pin(js, wait)
    js.press('.conversation-file-pin-action')
    js.press('.file-pin-menu:popover-open [aria-label=Tab]')
    # The PDF moved to its tab. The conversation still has its own pin.
    wait(SHEET)
    js.press('.file-sheet .conversation-preview-close')
    names = """[...document.querySelectorAll('.conversation-file-pins button:first-child,.file-tab button:first-of-type')]
        .map(b=>[b.title,b.getAttribute('aria-label'),b.innerText.trim()])"""
    wait(names + '.length===2')
    assert js(names) == [['paper.pdf'] * 3] * 2
    hide_locations(js, wait)
    assert js(names) == [['[path]'] * 3] * 2


def test_a_new_name_that_could_not_be_saved_is_not_shown(gone):
    js, wait = gone
    hide_locations(js, wait)
    before = js(STORED)
    js("""files.folder={state:'found',ref:'z'.repeat(32),label:'Final.pdf',location:'9'.repeat(64),contents:'2'.repeat(64)};
        const set=Storage.prototype.setItem;Storage.prototype.setItem=function(key,value){
          if(key.startsWith('oc-pinned-file:'))throw new DOMException('Full','QuotaExceededError');
          return set.call(this,key,value);};""")
    js.press(OPEN)
    wait(PDF)
    js('new Promise(done=>setTimeout(done,500))')
    assert js(STATUS) == '' and js(STORED) == before
    assert 'Final' not in js('document.body.innerText')


TAB = "document.querySelector('.file-tab [data-demo-path]').textContent"
TABS = "JSON.parse(localStorage.getItem('oc-file-tabs-v1')).map(({row,label})=>[row,label])"
SHEET = "document.querySelector('.file-sheet .conversation-markdown-pdf')!==null"


@pytest.fixture
def gone_tab(pdf_reader):
    """As `gone`, with the PDF kept in a tab of its own instead."""
    js, wait = pdf_reader
    js("document.querySelector('.conversation-files .conversation-file').click()")
    pin(js, wait, '[aria-label=Tab]')
    js.press('.conversation-preview-close')
    js("files.missing.push('P'.repeat(32));files.opened=[]")
    return js, wait


def test_a_tab_follows_a_renamed_pdf(gone_tab):
    js, wait = gone_tab
    js(FOUND)
    js.press('.file-tab button')
    wait(SHEET)
    assert js('files.opened') == ['z' * 32]
    assert js(TAB) == js("document.querySelector('.file-tab button').title") == '[A] - Final.pdf'
    assert js(TABS) == [['120', '[A] - Final.pdf']]
    # Moved to the conversation, the pin opens the same file by the same check.
    js.press('.file-sheet .conversation-file-pin-action')
    js.press('.file-pin-menu:popover-open [aria-label=ReviewFixture]')
    wait("!!document.querySelector('.conversation-panel:not(.file-sheet) .conversation-markdown-pdf')")
    assert js('files.opened') == ['z' * 32] * 2
    assert js(STORED) == {'row': '120', 'key': 'b' * 64, 'label': '[A] - Final.pdf'} and js(NAME) == '[A] - Final.pdf'


@pytest.mark.parametrize('place', ['ReviewFixture', 'Split', 'Tab'])
def test_a_tab_never_opens_an_old_name_used_again_without_a_choice(gone_tab, place):
    js, wait = gone_tab
    js(FOUND)
    js.press('.file-tab button')
    wait(SHEET)
    js(RETURN)
    if place == 'Tab':
        js.press('.file-sheet .conversation-preview-close')
        js.press('.file-tab button')
    else:
        js.press('.file-sheet .conversation-file-pin-action')
        js.press(f'.file-pin-menu:popover-open [aria-label={place}]')
    ask = '.conversation-file-pin-choices' if place == 'ReviewFixture' else '.file-sheet-status'
    offered = f"[...document.querySelectorAll('{ask} .oc-btn--text')].map(b=>b.textContent)"
    drawn = "document.querySelector('.conversation-markdown-pdf')!==null"
    wait(offered + '.length>0')
    assert js(offered) == ['paper.pdf'] and js('files.opened') == [] and not js(drawn)
    assert js(f"document.querySelector('{ask}').parentElement.textContent").startswith(RETURNED) or js(STATUS) == RETURNED
    js.press(ask + ' .oc-btn--text')
    wait(drawn)
    if place == 'ReviewFixture':
        assert js(STORED) == {'row': '120', 'key': 'b' * 64, 'label': 'paper.pdf'} and js(NAME) == 'paper.pdf'
    else:
        assert js(TABS) == [['120', 'paper.pdf']] and js(TAB) == 'paper.pdf'
        assert js("document.querySelectorAll('.file-tab').length") == 1


def move(js, place, panel='.conversation-panel:not(.file-sheet)'):
    js.press(panel + ' .conversation-file-pin-action')
    js.press(f'.file-pin-menu:popover-open [aria-label={place}]')


@pytest.fixture
def gone_both(pdf_reader):
    """The conversation and a tab both keep the PDF, which then gets a new name."""
    js, wait = pdf_reader
    js("document.querySelector('.conversation-files .conversation-file').click()")
    pin(js, wait)
    move(js, 'Tab')
    wait(SHEET)
    js.press('.file-sheet .conversation-preview-close')
    js("files.missing.push('P'.repeat(32));files.opened=[]")
    js(FOUND)
    return js, wait


ASKED = "[...document.querySelectorAll('.file-sheet-status .oc-btn--text')].map(b=>b.textContent)"


@pytest.mark.parametrize('place', ['Tab', 'Split'])
def test_a_tab_takes_over_the_new_name_that_the_conversation_followed(gone_both, place):
    js, wait = gone_both
    js.press(OPEN)
    wait(PDF)
    assert js(NAME) == '[A] - Final.pdf' and js(TABS) == [['120', 'paper.pdf']]
    js(RETURN)
    move(js, place)
    wait(ASKED + '.length>0')
    assert js(ASKED) == ['paper.pdf'] and js('files.opened') == [] and not js(SHEET)
    assert js(TABS) == [['120', '[A] - Final.pdf']]
    js.press('.file-sheet-status .oc-btn--text')
    wait(SHEET)
    assert js(TABS) == [['120', 'paper.pdf']]


def test_a_tab_keeps_the_new_name_when_the_old_one_is_moved_there(gone_both):
    js, wait = gone_both
    js.press('.file-tab button')
    wait(SHEET)
    js.press('.file-sheet .conversation-preview-close')
    js(RETURN)
    # The link in the message opens the file that has the old name now.
    js("document.querySelector('.conversation-files .conversation-file').click()")
    wait(PDF)
    js('files.opened=[]')
    move(js, 'Tab')
    wait(ASKED + '.length>0')
    assert js(ASKED) == ['paper.pdf'] and js('files.opened') == [] and not js(SHEET)
    assert js(TABS) == [['120', '[A] - Final.pdf']]


def test_the_conversation_keeps_the_new_name_when_a_tab_with_the_old_one_is_moved_there(gone_both):
    js, wait = gone_both
    js.press(OPEN)
    wait(PDF)
    js.press('.conversation-preview-close')
    js(RETURN)
    js.press('.file-tab button')
    wait(SHEET)
    js('files.opened=[]')
    move(js, 'ReviewFixture', '.file-sheet')
    wait(CHOICES + '.length>0')
    assert js(CHOICES) == ['paper.pdf'] and js(STATUS) == RETURNED
    assert js('files.opened') == [] and js(CLOSED) and js(NAME) == '[A] - Final.pdf'


def test_a_tab_offers_the_rebuilt_pdfs(gone_tab):
    js, wait = gone_tab
    js(f"show(3,'[A] - Final.pdf','{'7' * 64}')")
    js.press('.file-tab button')
    wait("document.querySelector('.file-sheet-status .oc-btn--text')?.textContent==='[A] - Final.pdf'")
    assert js("document.querySelector('.file-sheet-status').textContent").startswith(MISSING + NONE_SAME + CHOOSE)
    assert js(TABS) == [['120', 'paper.pdf']] and not js(SHEET)
    js.press('.file-sheet-status .oc-btn--text')
    wait(SHEET)
    assert js(TABS) == [['203', '[A] - Final.pdf']] and js(TAB) == '[A] - Final.pdf'


@pytest.fixture
def note_reader(pdf_reader):
    """The message has two notes; the second one links to the PDF."""
    js, wait = pdf_reader
    js(r"""(() => {
      const scope=id=>id[0].repeat(32),note=(id,label,key)=>({label,id:id.repeat(32),kind:'file',file_pin_key:key.repeat(64)});
      conversationView.close();
      Object.assign(files,{note,notes:{['N'.repeat(32)]:'# Guide\n\n[[paper.pdf#page=2]] [[more]] [other](sub/other.pdf)'}});
      files.row.references=[note('L','list.md','1'),note('N','guide.md','4')];
      files.source.reference=async id=>{files.opened.push(id);
        return {kind:'text',text:files.notes[id]||'# List\n\n[[another.pdf]]',document:scope(id),document_path:'/fixture/'+id[0]+'.md'};};
      files.source.documentLinks=async(id,links)=>({available:links.map(()=>true)});
      files.source.documentNote=async({document,target,wiki})=>{
        files.asked.push([document[0],target,wiki!==false]);
        return target==='more'?{kind:'text',text:'[[paper.pdf]]',document:'e'.repeat(32)}:
          {kind:'pdf',mime:'application/pdf',label:target.split('/').at(-1)};};
      conversationView.open();
    })()""")
    wait("document.querySelectorAll('.conversation-files .conversation-file').length===2")
    return js, wait


def follow(js, wait, link, note=1):
    if note is not None:
        js(f"document.querySelectorAll('.conversation-files .conversation-file')[{note}].click()")
    wait("document.querySelector('.conversation-preview-markdown a:not([aria-disabled])')!==null")
    js(f"[...document.querySelectorAll('.conversation-preview-markdown a')].find(a=>a.textContent.startsWith({json.dumps(link)})).click()")


def test_a_pdf_from_a_note_is_pinned_and_opened_from_the_pin(note_reader):
    js, wait = note_reader
    follow(js, wait, 'paper.pdf')
    pin(js, wait)
    labels = js(LABELS)
    assert labels == ['Back to previous note', 'Reply with reference', 'Full screen PDF', 'Add notes',
                      'Unpin file', 'Reveal in file manager', 'Read aloud', 'Close preview']
    stored = js(STORED)
    link = stored.pop('link')
    assert stored == {'row': '120', 'key': '4' * 64, 'label': 'paper.pdf'} and len(link) == 64
    # The note, another PDF of the note and a note further on are not the pinned file.
    js.press('.conversation-preview-back')
    wait(PRESSED + "==='false'")
    follow(js, wait, 'other', note=None)
    wait(PDF + '&&' + PRESSED + "==='false'")
    js.press('.conversation-preview-back')
    follow(js, wait, 'more', note=None)
    wait("document.querySelector('.conversation-preview-markdown')?.textContent==='paper.pdf'")
    follow(js, wait, 'paper.pdf', note=None)
    wait(PDF)
    wait("document.querySelector('.conversation-reveal')!==null")
    assert js(PRESSED) is None

    js("conversationView.close();files.opened=[];files.asked=[];conversationView.open()")
    wait('!!' + BAR)
    js.press(OPEN)
    wait(PDF + '&&' + PRESSED + "==='true'")
    # Only the pinned note was read, and the PDF came through its link.
    assert js('files.opened') == ['N' * 32]
    assert js("files.asked.every(([note,target,wiki])=>note==='N'&&target==='paper.pdf'&&wiki)")
    assert js(LABELS) == labels[1:] and js(STATUS) == ''
    js.press('.conversation-file-pin-action')
    assert js(BAR) is None and js(STORED) is None


def test_a_pdf_inside_a_note_is_pinned_from_full_screen(note_reader):
    js, wait = note_reader
    js("files.notes['N'.repeat(32)]='# Guide\\n\\n![[paper.pdf#page=2]]';"
       "document.querySelectorAll('.conversation-files .conversation-file')[1].click()")
    wait("document.querySelector('.conversation-markdown-expand')?.hidden===false")
    js("document.querySelector('.conversation-markdown-expand').click()")
    wait("document.querySelector('.conversation-preview').matches(':popover-open')")
    pin(js, wait)
    js("conversationView.close();files.asked=[];conversationView.open()")
    wait('!!' + BAR)
    js.press(OPEN)
    wait(PDF + '&&' + PRESSED + "==='true'")
    assert js("files.asked.every(([note,target])=>note==='N'&&target==='paper.pdf')") and js(STATUS) == ''


@pytest.mark.parametrize('change,reason', [
    ("files.notes['N'.repeat(32)]='# Guide'", 'The note no longer has a link to this PDF.'),
    # A note of the same name with the same link is another file.
    ("files.row.references[1]=files.note('Y','guide.md','5');files.notes['Y'.repeat(32)]='[[paper.pdf]]'",
     'The original message or file is no longer available in this conversation.'),
], ids=['link-removed', 'only-its-namesake'])
def test_a_pinned_pdf_the_note_no_longer_leads_to_is_told(note_reader, change, reason):
    js, wait = note_reader
    follow(js, wait, 'paper.pdf')
    pin(js, wait)
    before = js(STORED)
    js('conversationView.close();' + change + ';conversationView.open()')
    wait('!!' + BAR)
    js.press(OPEN)
    wait(STATUS + "!==''")
    assert js(STATUS) == reason and js(CLOSED) and js(STORED) == before
