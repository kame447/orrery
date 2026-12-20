"""The approved PDF preview keeps its browsing context when the original Composer sends."""
from test_conversation_review_regressions import cockpit, stable_roster


def test_pdf_and_conversation_stay_side_by_side_after_send(cockpit):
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
      window.pdfFixture = {url:URL.createObjectURL(new Blob([bytes],{type:'application/pdf'})),reads:0,sends:0};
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
    finally:
        js("URL.revokeObjectURL(pdfFixture.url)")
