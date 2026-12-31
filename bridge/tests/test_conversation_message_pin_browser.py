"""Message pins in a local Reader, using generated rows only."""
from test_conversation_file_pin_browser import cockpit, pin, reader


def test_message_and_file_pins_are_independent(cockpit):
    js, wait = reader(cockpit)
    pin(js, wait)
    first = '[data-event-id="120"] .conversation-message-pin'
    second = '[data-event-id="500"] .conversation-message-pin'
    js.press(first)
    js.press(second)
    assert js("document.querySelectorAll('.conversation-file-pins>div').length") == 3
    assert js("document.querySelector('.conversation-file-pins>div:nth-child(2)').textContent.includes('The notes')")
    assert js("JSON.parse(localStorage.getItem('oc-pinned-message:'+files.scope))") == [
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
    js.press('[data-event-id="120"] .conversation-message-pin')
    js("conversationView.close();files.hide=true;conversationView.open()")
    wait("document.querySelector('.conversation-file-pins')?.textContent==='Message #1'")
    js.press('.conversation-file-pins button')
    wait('document.activeElement?.dataset.eventId==="120"')
    assert js("document.querySelector('.conversation-file-pins').textContent") == '「Check the draft.」'
    js("conversationView.close();files.hide=false;files.row.ts='2026-01-03T10:00:00Z';conversationView.open()")
    wait("document.querySelector('.conversation-file-pins')?.textContent==='Message #1'")
    js.press('.conversation-file-pins button')
    wait("document.querySelector('.conversation-file-pin [role=status]')?.textContent.includes('not available')")
    assert js("document.activeElement?.dataset.eventId!=='120'")
    js("conversationView.close();files.scope='d'.repeat(64);conversationView.open()")
    wait('!!document.querySelector(\'[data-event-id="120"] .conversation-message-pin\')')
    assert js("document.querySelector('.conversation-file-pins')===null")
