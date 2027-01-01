"""Message pins in a local Reader, using generated rows only."""
import re

import pytest

from test_conversation_file_pin_browser import cockpit, pin, reader


def pin_message(js, wait, row='120'):
    control = f'[data-event-id="{row}"] .conversation-message-pin'
    js.press(control)
    wait(f"document.querySelector('{control}')?.getAttribute('aria-pressed')==='true'")


def test_message_and_file_pins_are_independent(cockpit):
    js, wait = reader(cockpit)
    pin(js, wait)
    first = '[data-event-id="120"] .conversation-message-pin'
    second = '[data-event-id="500"] .conversation-message-pin'
    pin_message(js, wait)
    pin_message(js, wait, '500')
    assert js("document.querySelectorAll('.conversation-file-pins>div').length") == 3
    assert js("document.querySelector('.conversation-file-pins>div:nth-child(2)').textContent.includes('The notes')")
    records = js("JSON.parse(localStorage.getItem('oc-pinned-message:'+files.scope))")
    assert all(re.fullmatch('[0-9a-f]{64}', item.pop('key')) for item in records)
    assert records == [
        {'row': '120', 'role': 'assistant', 'ts': None},
        {'row': '500', 'role': 'assistant', 'ts': None},
    ]
    assert js("JSON.parse(localStorage.getItem('oc-pinned-file:'+files.scope)).length") == 1
    js.press('.conversation-file-pins>div:nth-child(2) button')
    wait('document.activeElement?.dataset.eventId==="120"')
    js.press('.conversation-file-pins>div:nth-child(2) button[aria-label="Unpin message"]')
    assert js(f"document.querySelector('{first}').getAttribute('aria-pressed')") == 'false'
    assert js(f"document.querySelector('{second}').getAttribute('aria-pressed')") == 'true'
    js.press(second)
    assert js("localStorage.getItem('oc-pinned-message:'+files.scope)") is None
    assert js("document.querySelector('.conversation-file-pins').textContent") == 'Research.md'
    assert js("files.opened.length") == 1


def test_message_pin_retries_a_failed_digest_on_the_same_row(cockpit):
    js, wait = reader(cockpit)
    control = '[data-event-id="120"] .conversation-message-pin'
    js("""(()=>{window.pinRetryControl=document.querySelector('[data-event-id="120"] .conversation-message-pin');
      window.pinDigestAttempts=0;
      const original=crypto.subtle.digest,descriptor=Object.getOwnPropertyDescriptor(crypto.subtle,'digest');
      window.restorePinDigest=()=>descriptor?Object.defineProperty(crypto.subtle,'digest',descriptor):delete crypto.subtle.digest;
      Object.defineProperty(crypto.subtle,'digest',{configurable:true,value:function(algorithm,bytes){
        let input;
        try{input=JSON.parse(new TextDecoder().decode(bytes));}catch(_){}
        if(input?.[0]===files.scope&&input?.[1]===files.prefix&&input?.[2]==='120'&&++pinDigestAttempts===1)
          return Promise.reject(new Error('Fixture digest failed'));
        return original.call(this,algorithm,bytes);
      }})})()""")
    try:
        js.press(control)
        wait("toastEl.textContent.includes('Could not verify this message.')")
        assert js("pinDigestAttempts") == 1
        assert js("!localStorage.getItem('oc-pinned-message:'+files.scope)")
        assert js("pinRetryControl.isConnected&&pinRetryControl===document.querySelector('[data-event-id=\"120\"] .conversation-message-pin')")
        pin_message(js, wait)
        assert js("pinDigestAttempts") == 2
        assert js("JSON.parse(localStorage.getItem('oc-pinned-message:'+files.scope)).length") == 1
        js.press(control)
        wait("!localStorage.getItem('oc-pinned-message:'+files.scope)")
        assert js("pinDigestAttempts") == 2  # The verified identity is still memoized.
    finally:
        js("restorePinDigest()")


def test_message_pin_returns_to_an_earlier_user_row_and_rejects_reused_offset(cockpit):
    js, wait = reader(cockpit)
    js("""conversationView.close();
      files.row={id:'120',role:'user',kind:'text',text:'Check the draft.',truncated:false,ts:'2026-01-02T10:00:00Z'};
      files.tail.text=files.row.text;
      files.source.read=async(name,options)=>{
        if(options.after)return {...files.page([]),unchanged:true};
        if(options.before)return {...files.page([files.row]),before:files.prefix+':0'};
        return files.hide?{...files.page([files.tail]),before:files.prefix+':500',has_older:true}:files.page([files.row,files.tail]);
      };conversationView.open()""")
    wait('!!document.querySelector(\'[data-event-id="120"] .conversation-message-pin\')')
    pin_message(js, wait)
    js("conversationView.close();files.hide=true;conversationView.open()")
    wait("document.querySelector('.conversation-file-pins')?.textContent==='Message #1'")
    js.press('.conversation-file-pins button')
    wait('document.activeElement?.dataset.eventId==="120"')
    wait("document.querySelector('.conversation-file-pins').textContent==='“Check the draft.”'")
    wait("""document.querySelector('[data-event-id="120"] .conversation-message-pin')
        ?.getAttribute('aria-pressed')==='true'""")
    js("conversationView.close();files.hide=false;files.row.ts='2026-01-03T10:00:00Z';conversationView.open()")
    wait("document.querySelector('.conversation-file-pins')?.textContent==='Message #1'")
    js.press('.conversation-file-pins button')
    wait("document.querySelector('.conversation-file-pin [role=status]')?.textContent.includes('not available')")
    assert js("document.activeElement?.dataset.eventId!=='120'")
    js("conversationView.close();files.scope='d'.repeat(64);conversationView.open()")
    wait('!!document.querySelector(\'[data-event-id="120"] .conversation-message-pin\')')
    assert js("document.querySelector('.conversation-file-pins')===null")


@pytest.mark.parametrize('ts,change', [
    ('null', "files.row.text+=' Changed.'"),
    ("'2026-01-02T10:00:00Z'", "files.row.text+=' Changed.'"),
    ('null', "files.prefix='2'.repeat(24)"),
    ('null', "files.older=true"),
    ('null', """localStorage.setItem('oc-pinned-message:'+files.scope,
                JSON.stringify([{row:'120',role:'assistant',ts:null}]))"""),
], ids=['null-time', 'same-time', 'other-recording', 'same-text-other-row', 'legacy'])
def test_pin_never_labels_or_jumps_to_a_replacement(cockpit, ts, change):
    js, wait = reader(cockpit)
    js(f"""conversationView.close();files.row.ts={ts};
        files.row.text+=' /fixture/private.md';files.tail.text=files.row.text;files.tail.ts=files.row.ts;
        conversationView.open()""")
    wait('!!document.querySelector(\'[data-event-id="120"] .conversation-message-pin\')')
    pin_message(js, wait)
    assert js("!localStorage.getItem('oc-pinned-message:'+files.scope).includes('private.md')")
    js(f"conversationView.close();{change};conversationView.open()")
    wait("!!document.querySelector('.conversation-file-pins button')")
    js.press('.conversation-file-pins button')
    wait("document.querySelector('.conversation-file-pin [role=status]')?.textContent.includes('not available')")
    assert js("document.querySelector('.conversation-file-pins').textContent") == 'Message #1'
    assert js("""!document.activeElement?.dataset.eventId&&!document.querySelector(
        '.conversation-reference-target,.conversation-message-pin[aria-pressed=true]')""")
    js.press('.conversation-file-pins button[aria-label="Unpin message"]')
    assert js("!localStorage.getItem('oc-pinned-message:'+files.scope)")


@pytest.mark.parametrize('switch', [False, True], ids=['unpin', 'other-history'])
def test_delayed_pin_jump_keeps_the_current_reading_position(cockpit, switch):
    js, wait = reader(cockpit)
    pin_message(js, wait)
    js("""conversationView.close();
        files.source.read=async(name,options)=>{
          if(options.after)return {...files.page([]),unchanged:true};
          if(options.before){
            const older={...files.page([files.row]),before:files.prefix+':0'};
            await new Promise(done=>files.finish=done);
            return older;
          }
          const tail=Array.from({length:50},(_,i)=>({...files.tail,id:String(500+i)}));
          return {...files.page(tail),before:files.prefix+':500',has_older:true};
        };conversationView.open()""")
    wait("document.querySelector('.conversation-file-pins')?.textContent==='Message #1'")
    js.press('.conversation-file-pins button')
    wait("typeof files.finish==='function'")
    if switch:
        js("""conversationView.close();files.scope='d'.repeat(64);files.tail.text='Other history.';
            conversationView.open()""")
        wait("document.querySelector('.conversation-events').textContent.includes('Other history.')")
    else:
        js.press('.conversation-file-pins button[aria-label="Unpin message"]')
    js("""files.scroll=document.querySelector('[data-event-id="549"]').closest('.conversation-scroll');
        files.scroll.focus({preventScroll:true});files.scroll.scrollTop=files.scroll.scrollHeight;
        files.top=()=>document.querySelector('[data-event-id="549"]').getBoundingClientRect().top;
        new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))""")
    js("files.start=files.top();files.finish()")
    js("new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))")
    assert js("document.activeElement===files.scroll&&Math.abs(files.top()-files.start)<2")
    assert js("!document.querySelector('.conversation-reference-target,.conversation-file-pins')")
    if switch:
        assert js("!document.querySelector('[data-event-id=\"120\"]')")
