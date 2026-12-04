"""Reader lookup must preserve exact message IDs through JSON/JavaScript."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("case", ["unsafe-id", "safe-id", "shortened-subject", "astral-subject", "wrong-subject",
                                  "wrong-cut", "preview-ellipsis", "wrong-recipient", "wrong-sender"])
def test_mail_lookup_identity(case):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required to exercise the Reader script")
    path = Path(__file__).resolve().parents[1] / "conversation_mail.js"
    script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[1], 'utf8');
const marker = 'root.OrreryConversationMail=Object.freeze({render,refreshPeers,layout});';
assert.ok(source.includes(marker));
const calls = [], window = {};
let message = {id: 44060, sender: 'Sender', subject: '長い件名です。'.repeat(20),
               recipients: [{name:'Reader',kind:'to'}], body_md:'CANONICAL_BODY'};
let item = {message_id:44060, sender:'Sender', subject:message.subject,
            direction:'received', coverage:'preview'};
let expected = true;
switch(process.argv[2]){
case 'unsafe-id':
    // Two distinct SQLite IDs become the same JavaScript Number.
    item = JSON.parse('{"message_id":9007199254740993,"sender":"Sender","subject":"Subject","direction":"received","coverage":"preview"}');
    message = JSON.parse('{"id":9007199254740992,"sender":"Sender","subject":"Subject","recipients":[{"name":"Reader"}],"body_md":"WRONG_BODY"}');
    assert.equal(item.message_id, message.id);
    expected = false;
    break;
case 'safe-id':
    item.message_id = message.id = Number.MAX_SAFE_INTEGER;
    break;
case 'shortened-subject':
    // Same 20-code-point cut emitted by the Claude notification producer.
    item.subject = Array.from(message.subject).slice(0,20).join('') + '…';
    item.coverage = 'unavailable';
    break;
case 'astral-subject':
    message.subject = '𠮷語の件名  '.repeat(20);
    item.subject = Array.from(message.subject).slice(0,12).join('').trimEnd()+'…';
    item.coverage = 'unavailable';
    break;
case 'wrong-cut':
    item.subject = Array.from(message.subject).slice(0,5).join('')+'…';
    item.coverage = 'unavailable';
    expected = false;
    break;
case 'preview-ellipsis':
    item.subject = Array.from(message.subject).slice(0,20).join('')+'…';
    expected = false;
    break;
case 'wrong-recipient':
    message.recipients = [{name:'OtherReader'}];
    item.subject = Array.from(message.subject).slice(0,20).join('')+'…';
    item.coverage = 'unavailable';
    expected = false;
    break;
case 'wrong-sender':
    message.sender = 'OtherSender';
    item.subject = Array.from(message.subject).slice(0,20).join('')+'…';
    item.coverage = 'unavailable';
    expected = false;
    break;
case 'wrong-subject':
    item.subject = '別の件名…';
    item.coverage = 'unavailable';
    expected = false;
    break;
}
const details = {dataset:{},classList:{add(){}}};
const text = {textContent:'RECORDED_PREVIEW'}, notice = {hidden:false};
const ctx = {window,fetch: async (url)=>{
  calls.push(url);
  return {ok:true,json:async()=>({ok:true,message})};
}};
vm.createContext(ctx);
vm.runInContext(source.replace(marker,
  'root.OrreryConversationMail=Object.freeze({render,refreshPeers,layout,loadBody});'),ctx);
(async()=>{
  window.OrreryConversationMail.loadBody(details,text,notice,item,'Reader');
  await new Promise(resolve=>setImmediate(resolve));
  if (expected) {
    assert.deepEqual(calls,['/telemetry/mail/message?id='+String(item.message_id)]);
    assert.equal(text.textContent,'CANONICAL_BODY');
    assert.equal(notice.hidden,true);
  } else {
    assert.equal(text.textContent,'RECORDED_PREVIEW');
    assert.equal(notice.hidden,false);
    if(process.argv[2]==='unsafe-id') assert.deepEqual(calls,[]);
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", script, str(path), case],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
