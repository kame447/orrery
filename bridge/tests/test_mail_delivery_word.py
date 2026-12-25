"""Whether a Mail's notice reached the recipient's terminal, read from Telemetry and shown beside the time."""
from urllib.parse import unquote

import pytest

from test_conversation_review_regressions import cockpit
from test_proxy_coalesce import FakeDashboard, run

SETUP = """(()=>{window.states={};window.asked=[];const route=fetch;
  window.fetch=(input,options)=>{const url=new URL(input,location);
    if(url.pathname!=='/telemetry/mail/delivery')return route(input,options);
    const pairs=url.searchParams.getAll('of');asked.push(pairs);
    const answer=window.states?Response.json({ok:true,deliveries:pairs.map(pair=>{const [recipient,id]=pair.split(':');
      return {recipient,id:Number(id),state:'unknown',ts_unix:null,...states[pair]};})}):new Response('{}',{status:404});
    return window.late?new Promise(send=>{late=()=>send(answer);}):Promise.resolve(answer);};
  window.arrive=(id,recipients,more={})=>document.dispatchEvent(new CustomEvent('oc:mail',{detail:{messages:[{id,ts:1766500000+id,
    sender:'Sender',recipients:recipients.map(name=>({name,kind:'to'})),subject:'Mail '+id,excerpt:'Text '+id,body_md:'Text '+id,...more}]}}));
  window.row=id=>[...document.querySelectorAll('.mail-assignment')].find(row=>row.querySelector('.mail-subject').textContent==='Mail '+id);
  window.word=node=>node.querySelector('.mail-delivered')?.textContent??'';
  // What the mouse shows when it rests on the word.
  window.hint=node=>{const word=node.querySelector('.mail-delivered');word.scrollIntoView({block:'center'});
    const {left,top,height}=word.getBoundingClientRect();
    return document.elementFromPoint(left+9,top+height/2)?.closest('[title]')?.title;};
  window.drawer=document.querySelector('.maildrawer');
  window.openMail=id=>row(id).querySelector('button.mail-row-open').click();})()"""


@pytest.fixture
def mail(cockpit):
    js, wait, client, *_ = cockpit
    js(SETUP)
    return js, wait, client


def test_the_list_says_only_that_a_terminal_was_missing(mail):
    js, wait, _ = mail
    js("""states={'Missing:1':{state:'no_session',ts_unix:1766500010},'Done:2':{state:'delivered',ts_unix:1766500020},
                  'Unsure:3':{state:'unconfirmed',ts_unix:1766500030},'Done:5':{state:'delivered',ts_unix:1766500050},
                  'Missing:5':{state:'no_session',ts_unix:1766500050}};
          arrive(1,['Missing']);arrive(2,['Done']);arrive(3,['Unsure']);arrive(4,['Nothing']);arrive(5,['Done','Missing'])""")
    wait("word(row(1))==='Not delivered'")
    assert js("[2,3,4].map(id=>word(row(id)))") == ["", "", ""]
    # Mail 5 is one row for both recipients. The mouse finds there who had no terminal.
    wait("!document.querySelector('.mailcards').getAnimations({subtree:true}).length")  # the rows have stopped moving
    assert js("[word(row(5)),hint(row(5))]") == [
        "Not delivered", "Open request. Awaiting a reply. Missing had no open terminal when this was sent."]
    # Opened, a delivered Mail says so in grey; the others stay silent.
    for number, expected in ((2, "Delivered"), (3, ""), (4, ""), (1, "Not delivered")):
        js(f"openMail({number})")
        wait(f"drawer.querySelector('h2')?.textContent==='Mail {number}'")
        assert js("word(drawer)") == expected
    colour = "getComputedStyle(drawer.querySelector('.mail-delivered')).color"
    red = js(colour)
    js("openMail(2)")
    wait("word(drawer)==='Delivered'")
    assert js(colour) != red and js(colour) == js("getComputedStyle(drawer.querySelector('.drawer-route time')).color")


def test_a_state_that_comes_later_changes_the_word_but_not_the_open_text(mail):
    js, wait, _ = mail
    js("arrive(1,['Late']);arrive(2,['Other'])")
    wait("asked.length>=2")
    js("openMail(1)")
    wait("drawer.querySelector('h2')?.textContent==='Mail 1'&&drawer.querySelector('.mail-md')?.textContent.includes('Text 1')")
    # No other Mail comes: a roster tick ten seconds later asks once more, and later ticks ask nothing.
    js("""window.kept=drawer.querySelector('.mail-md');states={'Late:1':{state:'no_session',ts_unix:1766500010}};
          window.clock=Date.now;Date.now=()=>clock()+10000;document.dispatchEvent(new Event('oc:agents'))""")
    wait("word(row(1))==='Not delivered'&&word(drawer)==='Not delivered'")
    js("asked=[];document.dispatchEvent(new Event('oc:agents'))")
    assert js("asked.length") == 0
    js("states={'Late:1':{state:'delivered',ts_unix:1766500020}};arrive(4,['Other'])")
    wait("word(row(1))===''&&word(drawer)==='Delivered'")
    assert js("kept.isConnected&&kept===drawer.querySelector('.mail-md')")
    # Delivered is final: that Mail is not asked for again.
    js("asked=[];arrive(5,['Other'])")
    wait("asked.length>0")
    assert js("asked.flat().includes('Other:5')&&!asked.flat().includes('Late:1')")


def test_a_reply_ends_the_warning_only_for_the_recipient_who_wrote_it(mail):
    js, wait, _ = mail
    js("""states={'Missing:1':{state:'no_session',ts_unix:1766500010}};arrive(1,['Missing','Here'],{thread_id:'t'})""")
    wait("word(row(1))==='Not delivered'")
    js("openMail(1)")
    wait("word(drawer)==='Not delivered'")
    js("arrive(3,['Sender'],{sender:'Here',thread_id:'t'})")
    wait("row(1).textContent.includes('Text 3')")
    assert js("[word(row(1)),word(drawer)]") == ["Not delivered", "Not delivered"]
    # The Mail is still open when the other reply comes, and that one was written earlier.
    js("arrive(2,['Sender'],{sender:'Missing',thread_id:'t'})")
    wait("row(1).textContent.includes('Text 2')")
    assert js("[word(row(1)),word(drawer)]") == ["", ""]
    # In the view with a row for each recipient, a Mail opened from the row that still waits does not say it again.
    js("states['Missing:4']={state:'no_session',ts_unix:1766500040};arrive(4,['Missing','Quiet'],{thread_id:'u'})")
    wait("word(row(4))==='Not delivered'")
    js("arrive(5,['Sender'],{sender:'Missing',thread_id:'u'});localStorage.setItem('oc-mail-view','recipient');"
       "document.dispatchEvent(new CustomEvent('oc:prefs-changed',{detail:{keys:['oc-mail-view']}}))")
    js("[...document.querySelectorAll('.mail-assignee')].find(group=>group.textContent.includes('Quiet')).querySelector('.mail-row-open').click()")
    wait("drawer.querySelector('h2')?.textContent==='Mail 4'")
    assert js("word(drawer)") == ""


def test_only_a_later_answer_in_the_thread_ends_the_warning(mail):
    js, wait, _ = mail
    # A reply to a Mail without a thread takes the number of that Mail as its thread.
    js("""states={'Missing:3':{state:'no_session',ts_unix:1766500030},'Late:6':{state:'no_session',ts_unix:1766500060}};
          arrive(1,['Missing']);arrive(2,['Sender'],{sender:'Missing',thread_id:'1'});arrive(3,['Missing'],{thread_id:'1'});
          arrive(4,['Other'],{sender:'Missing',thread_id:'1'});
          arrive(6,['Late']);arrive(7,['Sender'],{sender:'Late'})""")
    wait("word(row(3))==='Not delivered'&&word(row(6))==='Not delivered'")
    assert js("Boolean(row(6).querySelector('[title^=\"Possible reply\"]'))")  # a guess
    js("arrive(5,['Sender'],{sender:'Missing',thread_id:'1'})")
    wait("word(row(3))===''")
    assert js("word(row(6))") == "Not delivered"


def test_an_older_empty_answer_does_not_take_back_what_is_known(mail):
    js, wait, _ = mail
    js("late=true;arrive(1,['Missing'])")  # asked before the watcher wrote anything
    wait("asked.length===1&&Boolean(row(1))")
    js("window.first=late;late=null;states={'Missing:1':{state:'no_session',ts_unix:1766500010}};openMail(1)")
    wait("word(drawer)==='Not delivered'")
    js("first();setTimeout(()=>{window.settled=true;},50)")
    wait("window.settled")
    assert js("[word(row(1)),word(drawer)]") == ["Not delivered", "Not delivered"]


def test_nothing_is_shown_without_the_record(mail):
    js, wait, _ = mail
    # An older Telemetry has no such page; an agent on another machine is not in this machine's record.
    js("states=null;arrive(1,['Missing']);arrive(2,['Far@node-b'])")
    wait("asked.length>0&&Boolean(row(1)&&row(2))")
    js("openMail(1)")
    wait("drawer.querySelector('h2')?.textContent==='Mail 1'")
    assert js("document.querySelectorAll('.mail-delivered').length") == 0
    assert js("asked.flat().every(pair=>!pair.includes('@'))")


def test_every_pair_is_passed_on_to_telemetry():
    dashboard = FakeDashboard(delay=0)
    run(lambda get, *_: get("/telemetry/mail/delivery?of=WorkerA:1&of=WorkerB:2&other=x"), dashboard)
    assert [unquote(path) for path in dashboard.asked] == ["/api/mail/terminal-delivery?of=WorkerA:1&of=WorkerB:2"]
