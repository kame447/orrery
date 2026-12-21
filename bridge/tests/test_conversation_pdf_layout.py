"""The approved PDF preview keeps its browsing context when the original Composer sends."""
import pytest

from test_conversation_review_regressions import cockpit, stable_roster


@pytest.fixture
def pdf_cockpit(cockpit):
    js, wait, _, _, enable = cockpit
    stable_roster(js)
    enable(count=1)
    js("conversationView.close()")
    js("""(() => {
      const objects = [
        '<< /Type /Catalog /Pages 2 0 R >>',
        '<< /Type /Pages /Count 3 /Kids [3 0 R 4 0 R 5 0 R] /MediaBox [0 0 200 200] >>',
        ...Array(3).fill('<< /Type /Page /Parent 2 0 R >>')
      ];
      let bytes = '%PDF-1.4\\n';
      const offsets = [];
      objects.forEach((object,index)=>{
        offsets.push(bytes.length);
        bytes += (index+1)+' 0 obj\\n'+object+'\\nendobj\\n';
      });
      const xref = bytes.length;
      bytes += 'xref\\n0 6\\n0000000000 65535 f \\n' +
        offsets.map(offset=>String(offset).padStart(10,'0')+' 00000 n \\n').join('') +
        'trailer\\n<< /Root 1 0 R /Size 6 >>\\nstartxref\\n'+xref+'\\n%%EOF\\n';
      const pdf=new Blob([bytes],{type:'application/pdf'});
      window.pdfFixture = {pdf,url:URL.createObjectURL(pdf),reads:0,sends:0};
      document.addEventListener('oc:prompt-submitted',event=>{
        if(event.detail.name==='ReviewFixture')pdfFixture.sends++;
      });
      const source=OrreryConversationSource.Source.prototype;
      const noteRef='a'.repeat(32),scope='d'.repeat(32);
      source.read=async()=>({ok:true,agent:'ReviewFixture',mode:'cursor',before:'start',after:'end',
        events:[{id:'pdf-guide',kind:'text',role:'assistant',text:'Report note',
          references:[{id:noteRef,label:'rollout.md',kind:'file'}]}]});
      source.reference=async(id,options)=>{
        if(id!==noteRef||options.reveal)throw Error('Wrong recorded note fixture');
        return {ok:true,kind:'text',text:'# Report\\n\\n[[report.pdf#page=3]]',
          document:scope,document_path:'/workspace/docs/rollout.md'};
      };
      source.documentLinks=async(id,links)=>({available:links.map(link=>id==='d'.repeat(32)&&link==='report.pdf')});
      source.documentNote=async({document,target,wiki})=>{
        if(document!=='d'.repeat(32)||target!=='report.pdf'||wiki===false)throw Error('Wrong PDF fixture');
        return {kind:'pdf',mime:'application/pdf',label:'report.pdf'};
      };
      source.documentMedia=async(ref,options)=>{
        if(ref.document!=='d'.repeat(32)||ref.target!=='report.pdf'||options.metadata!==true)
          throw Error('Wrong PDF grant fixture');
        pdfFixture.reads++;
        return {url:pdfFixture.url,mime:'application/pdf'};
      };
    })()""")
    try:
        js("conversationView.open()")
        wait("document.querySelector('.conversation-file') !== null")
        js("document.querySelector('.conversation-file').click()")
        wait("document.querySelector('.conversation-preview-markdown a:not([aria-disabled])') !== null")
        js("document.querySelector('.conversation-preview-markdown a').click()")
        wait("document.querySelector('.conversation-preview iframe')?.src.endsWith('#page=3')")
        yield js, wait
    finally:
        js("URL.revokeObjectURL(pdfFixture.url)")


def test_pdf_and_conversation_stay_side_by_side_after_send(pdf_cockpit):
    js, wait = pdf_cockpit
    assert js("""(() => {
          const panel=document.querySelector('.conversation-panel:not([hidden])');
          const thread=panel.querySelector('.conversation-thread');
          const preview=panel.querySelector('.conversation-preview');
          const left=thread.getBoundingClientRect(),right=preview.getBoundingClientRect();
          const frame=preview.querySelector('iframe');
          Object.assign(pdfFixture,{frame,window:frame.contentWindow,src:frame.getAttribute('src')});
          return getComputedStyle(thread).visibility==='visible'&&left.width>280&&right.width>280&&
            left.right<=right.left+1&&Math.abs(left.top-right.top)<=1;
        })()""")
    for i in range(1, 3):
        js(f"promptInput.value='Review PDF fixture {i}';sendPrompt()")
        wait(f"!promptBusy&&pdfFixture.sends==={i}")
        state = js("""(() => {
              const preview=document.querySelector('.conversation-preview');
              const frame=document.querySelector('.conversation-preview iframe');
              return {
                sameFrame:frame===pdfFixture.frame,
                sameWindow:Boolean(frame&&frame.contentWindow===pdfFixture.window),
                sameSrc:Boolean(frame&&frame.getAttribute('src')===pdfFixture.src),
                metadataReads:pdfFixture.reads,
                originalAttached:pdfFixture.frame.isConnected,
                previewHidden:preview?.hidden??null,
                pdfMode:preview?.classList.contains('conversation-preview-pdf')??null,
                mediaError:preview?.querySelector('.conversation-preview-content')?.textContent.includes('Media playback unavailable.')??false,
              };
            })()""")
        expected = {'sameFrame': True, 'sameWindow': True, 'sameSrc': True, 'metadataReads': 1}
        assert {key: state[key] for key in expected} == expected, f"PDF state after send {i}: {state}"
    assert js("packets.filter(p=>p.type==='submit-prompt').map(p=>[p.paneId,p.data])") == [
        ['%901', 'Review PDF fixture 1'], ['%901', 'Review PDF fixture 2']]
    js("document.querySelector('.conversation-preview-close').click()")
    wait("document.querySelector('.conversation-preview iframe')===null")


def test_pdf_note_uses_the_existing_local_composer_and_rejects_a_replaced_resource(pdf_cockpit):
    js, wait = pdf_cockpit
    submits = "packets.filter(packet=>packet.type==='submit-prompt')"
    note = "document.querySelector('.conversation-reply-note')"
    form = "document.querySelector('[aria-label=\"Add a note to this PDF\"]')"
    add = "document.querySelector('.conversation-preview-add-pdf-note-button')"
    js("""(() => {
      const frame=document.querySelector('.conversation-preview iframe');
      Object.assign(pdfFixture,{frame,frameWindow:frame.contentWindow,src:frame.getAttribute('src')});
      document.querySelector('.conversation-preview-add-pdf-note').click();
    })()""")
    assert js(f"!{form}.hidden && {form}.getClientRects().length>0")
    js(f"""{form}.querySelector('[aria-label="PDF page number or Obsidian link"]').value=
      '[[report.pdf#page=3&selection=1,2,3,4]]';
      {form}.querySelector('[aria-label="PDF quote"]').value='A synthetic PDF quotation.';
      {add}.click()""")
    assert js(f"{form}.querySelector('[role=status]').textContent.includes('Selection offsets were not saved.')")
    assert js("document.querySelectorAll('.conversation-reply-note').length") == 1
    assert js(f"{note}.querySelector('blockquote').textContent") == 'A synthetic PDF quotation.'
    assert js(f"{note}.textContent.includes('PDF page hint 3 · TeX location unverified')")
    assert js(f"promptSendBtn.disabled && {submits}.length===0")
    js(f"""(() => {{
      const field={note}.querySelector('[aria-label="Instruction for document note 1"]');
      field.value='Clarify the synthetic sentence.';
      field.dispatchEvent(new Event('input',{{bubbles:true}}));
    }})()""")
    wait("!promptSendBtn.disabled")
    js("promptSendBtn.click()")
    try:
        wait(f"!promptBusy && {submits}.length===1 && pdfFixture.sends===1")
    except AssertionError as error:
        state = js(f"""(() => {{
          const frame=document.querySelector('.conversation-preview iframe');
          return {{busy:promptBusy,disabled:promptSendBtn.disabled,submits:{submits}.length,
            accepted:pdfFixture.sends,toast:toastEl.textContent,pane:captureComposerTarget()?.paneId,
            active:activeSession(),sameFrame:frame===pdfFixture.frame,
            sameSource:frame?.getAttribute('src')===pdfFixture.src,
            notes:document.querySelectorAll('.conversation-reply-note').length}};
        }})()""")
        raise AssertionError(f"Normal PDF note not acknowledged: {state}") from error
    assert js(f"{submits}.map(packet=>[packet.paneId,packet.data])") == [[
        '%901',
        'Document notes: "ReviewFixture" | File: "report.pdf"'
        ' | Note 1: Heading: "PDF page hint 3 · TeX location unverified"'
        ' | Quote: "A synthetic PDF quotation." | Instruction: "Clarify the synthetic sentence."',
    ]]
    assert js("document.querySelector('.conversation-reply-reference').hidden")
    after_note = js("""(() => {
      const frame=document.querySelector('.conversation-preview iframe');
      return {frame:frame===pdfFixture.frame,window:!!frame&&frame.contentWindow===pdfFixture.frameWindow,
        src:!!frame&&frame.getAttribute('src')===pdfFixture.src, reads:pdfFixture.reads,
        attached:pdfFixture.frame.isConnected};
    })()""")
    assert after_note == {'frame':True,'window':True,'src':True,'reads':1,'attached':True}, after_note

    assert js(f"!{form}.hidden")
    js(f"""{form}.querySelector('[aria-label="PDF page number or Obsidian link"]').value='2';
      {form}.querySelector('[aria-label="PDF quote"]').value='A second synthetic quotation.';
      {add}.click()""")
    assert js(f"{note}.querySelector('blockquote').textContent") == 'A second synthetic quotation.'
    js(f"""(() => {{
      const field={note}.querySelector('[aria-label="Instruction for document note 1"]');
      field.value='Keep this instruction in the draft.';
      field.dispatchEvent(new Event('input',{{bubbles:true}}));
    }})()""")
    wait("!promptSendBtn.disabled")
    js("""(() => {
      pdfFixture.otherUrl=URL.createObjectURL(pdfFixture.pdf);
      pdfFixture.frame.src=pdfFixture.otherUrl+'#page=3';
    })()""")
    try:
        assert js("document.querySelector('.conversation-preview iframe')===pdfFixture.frame")
        js(f"""{form}.querySelector('[aria-label="PDF page number or Obsidian link"]').value='3';
          {form}.querySelector('[aria-label="PDF quote"]').value='Do not stage this replacement.';
          {add}.click()""")
        assert js(f"{form}.querySelector('[role=status]').textContent").startswith('The PDF or conversation changed.')
        assert js(f"{note}.querySelector('blockquote').textContent") == 'A second synthetic quotation.'
        assert js(f"{note}.querySelector('textarea').value") == 'Keep this instruction in the draft.'
        assert js("document.querySelectorAll('.conversation-reply-note').length") == 1
        assert js(f"!promptSendBtn.disabled && {submits}.length===1")
        js("promptSendBtn.click()")
        assert js("toastEl.textContent.includes('Reference belongs to ReviewFixture')")
        assert js(f"!promptBusy && {submits}.length===1 && pdfFixture.sends===1")
        assert js(f"{note}.querySelector('textarea').value") == 'Keep this instruction in the draft.'
    finally:
        js("URL.revokeObjectURL(pdfFixture.otherUrl)")

# Local synthetic regression only, no actual clipboard use.
def test_pdf_native_quote_paste_four_notes_and_refusal(pdf_cockpit):
    js, wait = pdf_cockpit
    js("document.querySelector('.conversation-preview-add-pdf-note').click()")
    form="document.querySelector('[aria-label=\\\"Add a note to this PDF\\\"]')"
    # Use document selector quoting via JS string.
    form="document.querySelector('[aria-label=\"Add a note to this PDF\"]')"
    assert js(f"document.activeElement === {form}.querySelector('[aria-label=\"PDF page number or Obsidian link\"]')")
    js("""(() => {
      const frame=document.querySelector('.conversation-preview iframe');
      pdfFixture.pasteOriginal={frame,view:frame.contentWindow,source:frame.src};
      window.syntheticQuotePaste=(value,which='PDF quote')=>{
        const input=document.querySelector('[aria-label="Add a note to this PDF"]').querySelector('[aria-label="'+which+'"]');
        const data=new DataTransfer();data.setData('text/plain',value);
        const evt=new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true});
        input.dispatchEvent(evt);return evt.defaultPrevented;
      };
    })()""")
    import json
    wrong='> Wrong page\n\n[[other.pdf#page=3&selection=1,0,2,4]]'
    assert js(f"!syntheticQuotePaste({json.dumps(wrong)})")
    assert js(f"{form}.querySelector('[aria-label=\"PDF quote\"]').value === ''")
    expected=[]
    for i in range(1,5):
        line=f'Synthetic quote {i}'
        sep='\r\n\r\n' if i%2==0 else '\n\n'
        val=f'> {line}{sep}[[report.pdf#page=3&selection=1,0,2,4|Page 3]]'
        target='PDF page number or Obsidian link' if i%2==0 else 'PDF quote'
        assert js(f"syntheticQuotePaste({json.dumps(val)}, {json.dumps(target)})")
        assert js(f"{form}.querySelector('[aria-label=\"PDF page number or Obsidian link\"]').value==='3'")
        assert js(f"{form}.querySelector('[aria-label=\"PDF quote\"]').value==={json.dumps(line)}")
        assert js("pdfFixture.sends===0")
        assert js("document.querySelectorAll('.conversation-reply-note').length")==i-1
        js("document.querySelector('.conversation-preview-add-pdf-note-button').click()")
        assert js("document.querySelectorAll('.conversation-reply-note').length")==i
        js(f"""(() => {{
          const input=document.querySelector('[aria-label="Instruction for document note {i}"]');
          input.value='Revise synthetic section {i}.';input.dispatchEvent(new Event('input',{{bubbles:true}}));
        }})()""")
        expected.append(line)
    fifth='> Fifth synthetic quote\n\n[[report.pdf#page=2&selection=1,0,2,4]]'
    assert js(f"syntheticQuotePaste({json.dumps(fifth)})")
    js("document.querySelector('.conversation-preview-add-pdf-note-button').click()")
    assert js("document.querySelectorAll('.conversation-reply-note').length")==4
    assert js(f"{form}.querySelector('[aria-label=\"PDF quote\"]').value==='Fifth synthetic quote'")
    assert js("toastEl.textContent")== 'Select up to four document notes.'
    assert js(f"{form}.querySelector('[role=status]').textContent") == ''
    assert js("pdfFixture.sends===0")
    js("promptSendBtn.click()")
    wait("!promptBusy && pdfFixture.sends===1")
    payload=js("packets.filter(p=>p.type==='submit-prompt').map(p=>[p.paneId,p.data])")
    assert len(payload)==1 and payload[0][0]=='%901'
    assert all(line in payload[0][1] for line in expected)
    assert 'selection=' not in payload[0][1] and 'Fifth synthetic quote' not in payload[0][1]
    assert js("""(() => {
      const frame=document.querySelector('.conversation-preview iframe');
      return frame===pdfFixture.pasteOriginal.frame&&frame.contentWindow===pdfFixture.pasteOriginal.view&&
             frame.src===pdfFixture.pasteOriginal.source&&pdfFixture.reads===1;
    })()""")
