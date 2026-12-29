"""Under an open document the draft is a short list, as wide as the composer below it."""
import json

import pytest

from selecting import add_quote
from test_conversation_reply import DOCUMENT_PATH, ready_document, select_document
from test_conversation_review_regressions import cockpit, stable_roster  # noqa: F401
from test_pdf_everywhere import SHUT

NAME = DOCUMENT_PATH.rsplit('/', 1)[1]
LOOK = """(()=>{const card=document.querySelector('.pin-card'),shown=e=>Boolean(e?.offsetHeight),
  box=e=>e.getBoundingClientRect(),names=[...card.querySelectorAll('.pin-name')].filter(shown),inner=box(card.querySelector('.pin-head'));
  return {under:card.parentElement.className,height:box(card).height,left:box(card).left,right:box(card).right,
    composer:[box(document.querySelector('.prompt-card')).left,box(document.querySelector('.prompt-card')).right],
    title:card.querySelector('.pin-head strong').textContent,head:inner.height,
    fold:box(card.querySelector('.pin-head button:last-child')).right-inner.right,
    buttons:[...card.querySelectorAll('.pin-head button:not(.pin-restore)')].map(e=>box(e).width),
    cut:[...card.querySelectorAll('.pin-text')].map(e=>e.scrollHeight-e.clientHeight),
    names:names.map(e=>e.textContent),hint:shown(card.querySelector('.pin-hint'))?card.querySelector('.pin-hint').textContent:null}})()"""


def quoted(cockpit):  # noqa: F811
    js, wait, _ = ready_document(cockpit)
    select_document(js, wait)
    add_quote(js, wait)
    wait("Boolean(document.querySelector('.file-notes .pin-card')?.offsetHeight)")
    return js, wait


def add_note(js, path):
    js(f"""pinDeck.reader.add({{kind:'document',agent:'ReviewFixture',path:{json.dumps(path)},heading:'',text:'Other passage',
      comment:'',documentToken:'E'.repeat(32),isCurrent:()=>true}},null,{{append:true}})""")


def test_one_file_is_named_once_beside_the_title(cockpit):  # noqa: F811
    js, wait = quoted(cockpit)
    look = js(LOOK)
    assert look['under'] == 'file-notes' and look['names'] == [] and look['hint'] == NAME
    assert look['height'] < 110, look
    assert abs(look['left'] - look['composer'][0]) < 2 and abs(look['right'] - look['composer'][1]) < 2, look
    # A note on a second file needs both names again.
    add_note(js, '/workspace/docs/other.md')
    wait("document.querySelectorAll('.pin-line').length===2")
    look = js(LOOK)
    assert sorted(look['names']) == ['other.md', NAME] and look['hint'] is None
    # Folded, the card says which file it is about, as before.
    js("document.querySelector('.pin-head [aria-label=\"Collapse\"]').click()")
    wait("document.querySelector('.pin-card').classList.contains('folded')")
    assert js(LOOK)['hint'] == NAME


def test_the_draft_in_the_conversation_keeps_its_form(cockpit):  # noqa: F811
    js, wait = quoted(cockpit)
    js(f'{SHUT}.click()')
    wait("Boolean(document.querySelector('.conversation-scroll .pin-card')?.offsetHeight)")
    look = js(LOOK)
    assert look['names'] == [NAME] and look['hint'] is None, json.dumps(look)


@pytest.mark.parametrize('folded', (False, True))
def test_a_note_written_under_the_document_is_not_cut_in_the_conversation(cockpit, folded):  # noqa: F811
    js, wait = quoted(cockpit)
    js("""(()=>{const t=document.querySelector('.pin-text');t.focus();t.value='1\\n2\\n3';t.dispatchEvent(new Event('input',{bubbles:true}));t.blur()})()""")
    assert js(LOOK)['cut'] == [0]
    if folded:
        js("document.querySelector('.pin-head [aria-label=\"Collapse\"]').click()")
    js(f'{SHUT}.click()')
    wait("Boolean(document.querySelector('.conversation-scroll .pin-card')?.offsetHeight)")
    if folded:
        js("document.querySelector('.pin-head [aria-label=\"Expand\"]').click()")
        wait("!document.querySelector('.pin-card').classList.contains('folded')")
    assert js(LOOK)['cut'] == [0]


def test_the_buttons_stay_at_the_right_whatever_the_header_says(cockpit):  # noqa: F811
    js, wait = quoted(cockpit)
    js("""(()=>{const card=document.querySelector('.pin-card');card.style.width='330px';
      for(const note of pinDeck.reader.notes)note.path='/workspace/docs/'+'a-very-long-file-name-'.repeat(6)+'.md';
      pinDeck.reader.repaint?.()})()""")
    add_note(js, '/workspace/docs/' + 'a-very-long-file-name-' * 6 + '.md')
    wait("document.querySelectorAll('.pin-line').length===2")
    # One long name, open: it gives way, the title and the buttons do not.
    look = js(LOOK)
    assert look['hint'] and look['buttons'] == [30, 30] and abs(look['fold']) < 1 and look['head'] <= 32, look
    # Folded in a narrow card the name is left out, and the buttons stay.
    js("document.querySelector('.pin-head [aria-label=\"Collapse\"]').click()")
    wait("document.querySelector('.pin-card').classList.contains('folded')")
    look = js(LOOK)
    assert look['hint'] is None and look['buttons'] == [30, 30] and abs(look['fold']) < 1, look
    js("document.querySelector('.pin-head [aria-label=\"Expand\"]').click()")
    # While sending nothing moves; a send that needs checking has its own header.
    before = js(LOOK)
    js("void pinDeck.submit(()=>new Promise(done=>window.finishSend=done),()=>{})")
    wait("document.querySelector('.pin-head').textContent.startsWith('Sending')&&Boolean(window.finishSend)")
    look = js(LOOK)
    assert look['height'] == before['height'] and look['hint'] == before['hint'], (before, look)
    js("finishSend('unknown')")
    wait("document.querySelector('.pin-head').textContent.startsWith('Check delivery')")
    look = js(LOOK)
    assert look['hint'] is None and len(look['names']) == 1 and look['buttons'] == [30, 30], look
