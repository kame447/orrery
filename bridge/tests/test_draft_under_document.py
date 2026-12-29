"""Under an open document the draft is a short list, as wide as the composer below it."""
import json

from selecting import add_quote
from test_conversation_reply import DOCUMENT_PATH, ready_document, select_document
from test_conversation_review_regressions import cockpit, stable_roster  # noqa: F401
from test_pdf_everywhere import SHUT

LOOK = """(()=>{const card=document.querySelector('.pin-card'),shown=e=>Boolean(e?.offsetHeight),
  box=e=>e.getBoundingClientRect(),names=[...card.querySelectorAll('.pin-name')].filter(shown);
  return {under:card.parentElement.className,height:box(card).height,left:box(card).left,right:box(card).right,
    composer:[box(document.querySelector('.prompt-card')).left,box(document.querySelector('.prompt-card')).right],
    names:names.map(e=>e.textContent),hint:shown(card.querySelector('.pin-hint'))?card.querySelector('.pin-hint').textContent:null}})()"""


def test_one_file_is_named_once_beside_the_title(cockpit):  # noqa: F811
    js, wait, _ = ready_document(cockpit)
    select_document(js, wait)
    add_quote(js, wait)
    wait("Boolean(document.querySelector('.file-notes .pin-card')?.offsetHeight)")
    name = DOCUMENT_PATH.rsplit('/', 1)[1]
    look = js(LOOK)
    assert look['under'] == 'file-notes' and look['names'] == [] and look['hint'] == name
    assert look['height'] < 110, look
    assert abs(look['left'] - look['composer'][0]) < 2 and abs(look['right'] - look['composer'][1]) < 2, look
    # A note on a second file needs both names again.
    js("""pinDeck.reader.add({kind:'document',agent:'ReviewFixture',path:'/workspace/docs/other.md',heading:'',text:'Other passage',
      comment:'',documentToken:'E'.repeat(32),isCurrent:()=>true},null,{append:true})""")
    wait("document.querySelectorAll('.pin-line').length===2")
    look = js(LOOK)
    assert sorted(look['names']) == ['other.md', name] and look['hint'] is None
    # Folded, the card says which file it is about, as before.
    js("document.querySelector('.pin-head [aria-label=\"Collapse\"]').click()")
    wait("document.querySelector('.pin-card').classList.contains('folded')")
    assert js(LOOK)['hint'] == name


def test_the_draft_in_the_conversation_keeps_its_form(cockpit):  # noqa: F811
    js, wait, _ = ready_document(cockpit)
    select_document(js, wait)
    add_quote(js, wait)
    wait("Boolean(document.querySelector('.file-notes .pin-card')?.offsetHeight)")
    js(f'{SHUT}.click()')
    wait("Boolean(document.querySelector('.conversation-scroll .pin-card')?.offsetHeight)")
    look = js(LOOK)
    assert look['names'] == [DOCUMENT_PATH.rsplit('/', 1)[1]] and look['hint'] is None, json.dumps(look)
