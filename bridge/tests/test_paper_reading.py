"""Reading a whole paper aloud: page turns, pages with nothing to read, long sessions."""
import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import orrery_backend
from conversation_preview import (RECORDED_PDF_TTL, PreviewUnavailable, RecordedDesktopPdfOrigin,
                                  ReferenceStore)

BRIDGE = Path(__file__).resolve().parents[1]


def test_an_opened_recorded_pdf_outlasts_a_long_paper_but_a_changed_file_does_not(tmp_path):
    now = [0.0]
    store = ReferenceStore(workspace_roots=(str(tmp_path),), clock=lambda: now[0])
    pdf = tmp_path / 'paper.pdf'
    pdf.write_bytes(b'%PDF-1.4\n%%EOF\n')
    origin = RecordedDesktopPdfOrigin({'name': 'Reader'}, 1, 0, 'digest')
    recorded = store.grant_media(pdf, origin=origin)['media']
    plain = store.grant_media(pdf)['media']
    now[0] = 3 * 3600
    grant = store.media_context(recorded)
    assert store.read_saved_pdf_for_speech(recorded, current=lambda: True, sealed_desktop_grant=grant)
    with pytest.raises(PreviewUnavailable):
        store.media_context(plain)
    pdf.write_bytes(b'%PDF-1.4\n% another version\n%%EOF\n')
    with pytest.raises(PreviewUnavailable):
        store.read_saved_pdf_for_speech(recorded, current=lambda: True, sealed_desktop_grant=grant)
    now[0] = RECORDED_PDF_TTL + 1
    with pytest.raises(PreviewUnavailable):
        store.media_context(recorded)


SCRIPT = r"""
globalThis.window=globalThis;
eval(require('fs').readFileSync(process.argv[1],'utf8'));
const cases=JSON.parse(process.argv[2]);
(async()=>{
  const out=[];
  for(const {pages,start} of cases){
    const opened=[],wav=new ArrayBuffer(48),v=new DataView(wav),tag=(at,s)=>[...s].forEach((c,i)=>v.setUint8(at+i,c.charCodeAt(0)));
    tag(0,'RIFF');v.setUint32(4,40,true);tag(8,'WAVEfmt ');v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);
    v.setUint32(24,24000,true);v.setUint32(28,48000,true);v.setUint16(32,2,true);v.setUint16(34,16,true);tag(36,'data');v.setUint32(40,4,true);
    let players=0,stops=0;
    const media='m'.repeat(32),signal=new AbortController().signal;
    const authority={media,generation:1,signal,current:()=>true},viewer={isConnected:true};
    const scope={...authority,owner:'o',viewTicket:'t'};
    const adapter=OrreryPaperSpeech.adapter({enabled:true,opaque:true,maxClips:9,lookupView:()=>scope,
      createPlayer:()=>{players++;return {play:async(w,live,on)=>{on();return stops===0;},stop:()=>{stops++;}};},
      native:{register:async()=>({kind:'registered',leaseId:'l'}),revoke:async()=>({kind:'closed'}),cancel:async()=>{},
        open:async a=>{opened.push(a.start===undefined?a.page:[a.page,a.start,a.startText]);
          let kind=pages[a.page-1]??'page-range';
          if(kind==='once'){pages[a.page-1]='text';kind='unavailable';}
          return kind==='text'||kind==='mixed'?{kind:'opened',jobId:'j'+a.page,page:a.page,pageCount:pages.length,skipped:kind==='mixed'}:{kind:'blocked',reason:kind};},
        next:async a=>a.index<2?{kind:'chunk',jobId:a.jobId,index:a.index,wav:[...new Uint8Array(wav)]}:{kind:'done',jobId:a.jobId,index:a.index}}});
    const result=await adapter.leaseForView(viewer,authority).readDocument({start,playbackRate:1,signal});
    out.push({status:result.status,skipped:result.skipped,opened,players});
  }
  console.log(JSON.stringify(out));
})();
"""


@pytest.mark.skipif(shutil.which('node') is None, reason='node is required')
def test_pages_without_japanese_are_passed_over_and_the_document_still_ends():
    cases = [
        dict(pages=['text', 'text']),
        dict(pages=['language', 'text', 'empty', 'mixed']),   # cover, body, figure page, body
        dict(pages=['text', 'text', 'language']),             # references at the end
        dict(pages=['language', 'empty']),                    # nothing to read at all
        dict(pages=['text', 'unavailable', 'text']),          # a real failure is not skipped
        dict(pages=['text', 'once', 'text']),                 # a missed page turn is tried again
        dict(pages=['text', 'text', 'text'], start=dict(page=2, at=7, text='選んだ文')),
    ]
    run = subprocess.run(['node', '-e', SCRIPT, str(BRIDGE / 'paper_speech.js'), json.dumps(cases)],
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == [
        dict(status='done', skipped=False, opened=[1, 2], players=1),
        dict(status='done', skipped=True, opened=[1, 2, 3, 4], players=1),
        dict(status='done', skipped=True, opened=[1, 2, 3], players=1),
        dict(status='empty', skipped=True, opened=[1, 2, 3], players=1),
        dict(status='unavailable', skipped=False, opened=[1, 2, 2], players=1),
        dict(status='done', skipped=False, opened=[1, 2, 2, 3], players=1),
        dict(status='done', skipped=False, opened=[[2, 7, '選んだ文'], 3], players=1),
    ]


def test_the_next_page_may_be_asked_for_as_soon_as_a_reply_arrives():
    """The reply can reach the screen before the server has finished the task that sent it."""
    async def run():
        seen, actions = [], set()

        class Peer:
            async def send_json(self, payload):
                seen.append((payload['requestId'], len(actions)))
                await asyncio.sleep(0.05)  # a busy server is still inside this call

        request = SimpleNamespace(app={}, remote='127.0.0.1', headers={})
        task = asyncio.create_task(orrery_backend._paper_ws_action(
            request, Peer(), {'type': 'paper-lease-revoke', 'requestId': 'r1', 'leaseId': 'l'},
            {'open_id': None, 'ticket': None}, actions))
        actions.add(task)
        task.add_done_callback(actions.discard)
        await task
        return seen
    assert asyncio.run(run()) == [('r1', 0)]


def small_pdf(rows):
    """One page of Helvetica lines: (font size, x, distance from the top, text)."""
    body = ''.join(f'BT /F {size} Tf {x} {800 - top} Td ({text}) Tj ET\n' for size, x, top, text in rows).encode()
    parts = [b'<</Type/Catalog/Pages 2 0 R>>', b'<</Type/Pages/Kids[3 0 R]/Count 1>>',
             b'<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R/Resources<</Font<</F 5 0 R>>>>>>',
             b'<</Length %d>>stream\n%s\nendstream' % (len(body), body),
             b'<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>']
    data, offsets = b'%PDF-1.4\n', []
    for number, part in enumerate(parts, 1):
        offsets.append(len(data))
        data += b'%d 0 obj%s\nendobj\n' % (number, part)
    table = len(data)
    data += b'xref\n0 6\n0000000000 65535 f \n' + b''.join(b'%010d 00000 n \n' % at for at in offsets)
    return data + b'trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF' % table


@pytest.mark.skipif(sys.platform != 'darwin' or shutil.which('swiftc') is None, reason='PDFKit and the Swift compiler are required')
def test_words_inside_figures_and_tables_are_left_out_but_captions_are_read(tmp_path):
    reader = tmp_path / 'reader'
    subprocess.run(['swiftc', str(BRIDGE.parent / 'app/src-tauri/helpers/pdf-page-reader.swift'), '-o', str(reader)],
                   check=True, capture_output=True, timeout=120)
    long = 'and this sentence of the body goes on to the right margin'
    pdf = small_pdf([(10, 60, 60, 'Before the figure ' + long), (7, 100, 100, 'Input label'), (14, 200, 110, 'A'),
                     (7, 260, 120, 'Output label'), (10, 60, 150, 'Fig. 1: The caption'),
                     (10, 60, 190, 'Between them ' + long), (10, 60, 230, 'Table 1: Another caption'),
                     (8, 60, 246, 'Cell one'), (8, 260, 246, 'Cell two'), (8, 60, 258, 'Cell three'),
                     (10, 60, 300, 'After the table ' + long), (8, 60, 700, 'A small footnote stays')])

    def read(*args):
        run = subprocess.run([str(reader), '1', *args], input=pdf, capture_output=True, timeout=30)
        return json.loads(run.stdout)
    page = read()
    text = page['text']
    for kept in ('Before the figure', 'Fig. 1: The caption', 'Between them', 'Table 1: Another caption',
                 'After the table', 'A small footnote stays'):
        assert kept in text
    assert 'label' not in text and 'Cell' not in text
    # Selecting text there still works, and reading starts from it.
    line = next(line for line in read('lines')['lines'] if line['text'] == 'Input label')
    assert read(str(line['start']))['text'].startswith('Input label')
    # `at` names each visible character of the text by its number on the page.
    ink = {line['start'] + n: c for line in read('lines')['lines']
           for n, c in enumerate(''.join(line['text'].split()))}
    for reply in (page, read(str(line['start'] + 2))):
        places = [at for start, count in reply['at'] for at in range(start, start + count)]
        assert ''.join(ink[at] for at in places) == ''.join(reply['text'].split())
