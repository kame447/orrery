"""Prototype: Converse follows the center pane. The recipient of speech must never be wrong."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import voice_gateway  # noqa: E402

# Replays what the page sent through the gateway's real turn logic.
GATEWAY = """
import json, sys
sys.path.insert(0, "bridge" if __import__("os").path.isdir("bridge") else ".")
from voice_gateway import Turns
log, texts = json.load(sys.stdin)
turns, events = Turns(), []
def advance():
    while (item := turns.advance()):
        if isinstance(item, dict):
            events.append(item)
        else:
            turns.resolve({"generation": turns.generation, "text": texts.pop(0)})
for entry in log:
    if isinstance(entry, int):
        turns.add(bool(entry), bytes(640))
        advance()
    elif entry.startswith("mark:"):
        turns.mark = int(entry[5:])
    elif entry in ("playback", "barge_in", "playback_end"):
        turns.reset()
print(json.dumps(events))
"""

HARNESS = """
const assert=require('node:assert/strict');
const {spawnSync}=require('node:child_process');
const [,scenario,stored,python,gateway]=process.argv;
const controls={};
const get=id=>controls[id]??={children:[],style:{},after(){},before(x){controls[x.id]=x},append(){},replaceChildren(){},
  focus(){},setAttribute(k,v){this[k]=v},toggleAttribute(k,on){this[k]=on},getContext:()=>({clearRect(){}})};
let ws,now=100000;
global.window=global;
Object.defineProperty(performance,'now',{value:()=>now});
global.document={hidden:true,documentElement:{dataset:{}},getElementById:get,createElement:()=>({style:{},append(){}}),createTextNode:t=>t};
global.location={host:'fixture'};
const on={};
global.addEventListener=(type,run)=>{on[type]=run};
global.matchMedia=()=>({matches:true});
global.getComputedStyle=()=>({color:'white'});
const ticks=[],realInterval=setInterval;
global.setInterval=f=>{ticks.push(f);return ticks.length};
global.clearInterval=()=>{};
const toasts=[];
global.showToast=m=>toasts.push(m);
const saved=new Map(Object.entries(JSON.parse(stored)));
global.localStorage={getItem:k=>saved.get(k)??null,setItem:(k,v)=>saved.set(k,v)};
global.OrreryDemo={ready:Promise.resolve(),mask:s=>s};
global.loadCockpitAsset=async()=>{};
global.promptRecipients={names:[],hasRemote:()=>false};
global.promptRecipientRevision=0;
global.activeRemoteTab=()=>null;
global.promptBusy=false;
global.pendingAgentAction=global.inspectPrompt=()=>false;
global.readerApproval=global.readerReply=null;
global.composerVocabulary=()=>({program:'claude'});
global.STEER_PROGRAMS=new Set(['claude']);
global.nativeQueueText=()=>true;
global.promptInput={value:'',dispatchEvent(){}};
global.promptFiles={entries:[]};
global.pushPromptHistory=()=>{};
const agents={},panes={};
for(const name of ['QuietCurie','SunnyEuler','BoldBohr']){
  agents[name]={running:true,program:'claude',provider:'anthropic',act_state:'wait'};
  panes[name]={session:name};
}
let front='QuietCurie';
global.activeSession=()=>front;
global.captureComposerTarget=(id=front)=>panes[id]?{paneId:id,pane:panes[id],session:id,socket:1,incarnation:'i'}:null;
global.currentAgentNamed=name=>agents[name]??null;
global.sameSteerTarget=(a,b)=>Boolean(a&&b&&a.pane===b.pane&&a.session===b.session);
global.AudioContext=class{
  currentTime=1;destination={};
  audioWorklet={addModule:async()=>{}};
  createMediaStreamSource(){return {connect(){}}}
  async resume(){} async close(){}
};
let node;
global.AudioWorkletNode=class{constructor(){node=this}port={postMessage(){}};connect(){}disconnect(){}};
const track={stop(){},getSettings:()=>({echoCancellation:true})};
Object.defineProperty(global,'navigator',{value:{mediaDevices:{getUserMedia:async()=>({getTracks:()=>[track],getAudioTracks:()=>[track]})}}});
global.fetch=async()=>({ok:true,json:async()=>({ticket:'sample',finish:true})});
global.WebSocket=class{static OPEN=1;readyState=1;bufferedAmount=0;sent=[];constructor(){ws=this}
  send(s){this.sent.push(typeof s==='string'?s:new Uint8Array(s)[0])}close(){}};
const pages={};
global.OrreryConversationSource={Source:class{
  async read(name,{after}){
    if(!after)return {after:'c0',events:[]};
    const events=pages[name]?.shift();
    if(!events)await new Promise(r=>realTimeout(r,5));
    return {after:'c1',events:events??[]};
  }}};
const realTimeout=setTimeout;
global.setTimeout=(f,ms)=>realTimeout(f,ms>1000?ms:Math.min(ms,5));
const sent=[];
global.sendPreparedPrompt=async([record],text)=>{
  sent.push([record.name,record.target.session,text.split(' [Voice ')[0]]);
  if(answers[record.name]){
    pages[record.name]=[[{id:'u'+sent.length,kind:'text',role:'user',text},
      ...answers[record.name].map((text,i)=>({id:'a'+sent.length+i,kind:'text',role:'assistant',text}))]];
  }
  return [{status:outcome}];
};
let answers={},outcome='accepted';
const submitted=[];
global.sendPrompt=opts=>{submitted.push([front,promptInput.value]);promptInput.value=''};
require('./voice_ui.js');
const click=name=>get('voice'+name).onclick({stopPropagation(){}});
const settle=(ms=40)=>new Promise(r=>realTimeout(r,ms));
let generation=()=>ws.sent.filter(s=>['playback','barge_in','playback_end'].includes(s)).length;
const emit=event=>ws.onmessage({data:JSON.stringify(event)});
const frames=(n,voiced)=>{for(let i=0;i<n;i++){
  const pcm=new ArrayBuffer(641);new Uint8Array(pcm)[0]=voiced;
  node.port.onmessage({data:{pcm,level:0,generation:generation()}});now+=20;}};
const say=(n=30)=>frames(n,1),quiet=(n=80)=>frames(n,0);
let from=0;
const recognize=(...texts)=>{
  const log=ws.sent.slice(from).filter(s=>typeof s==='number'||/^(mark:|playback|barge_in)/.test(s));
  const prior=ws.sent.slice(0,from).filter(s=>typeof s!=='number'&&/^(mark:|playback|barge_in)/.test(s));
  from=ws.sent.length;
  const run=spawnSync(python,['-c',gateway],{input:JSON.stringify([[...prior,...log],texts]),encoding:'utf8'});
  assert.equal(run.status,0,run.stderr);
  return JSON.parse(run.stdout);
};
const spoken=()=>ws.sent.filter(s=>typeof s==='string'&&s.startsWith('tts:say:')).map(s=>s.slice(s.indexOf(':',8)+1));
const tick=()=>{now+=2000;ticks.forEach(f=>f())};
const finish=()=>{emit({tts:'end',generation:generation()});};
const enter=()=>sendPrompt({fromEnter:true});
(async()=>{
  get('voiceSetup').hidden=true;
  click('Start');
  await settle();
  emit({ready:'MLX'});
  click('Talk');
  emit({tts:'ready',epoch:generation()});
  const who=()=>sent.map(([name,session,text])=>{assert.equal(name,session);return [name,text]});
  %s
  process.exit(0);
})().catch(error=>{console.error(error);process.exit(1)});
"""

SCENARIOS = {
    "switched while talking": """
      say(20);front='SunnyEuler';say(20);quiet();
      recognize('Check the build').forEach(emit);await settle();
      assert.deepEqual(who(),[['QuietCurie','Check the build']]);
    """,
    "switched while waiting for the text": """
      say();quiet();const events=recognize('Check the build');
      front='SunnyEuler';quiet(5);
      events.forEach(emit);await settle();
      assert.deepEqual(who(),[['QuietCurie','Check the build']]);
    """,
    "unfinished speech joined": """
      say();quiet(55);say();quiet();front='SunnyEuler';quiet(5);
      recognize('あとね、この','あとね、この画面').forEach(emit);await settle();
      assert.deepEqual(who(),[['QuietCurie','あとね、この画面']]);
    """,
    "unfinished speech is not joined across agents": """
      say();quiet(55);front='SunnyEuler';say();quiet();
      recognize('あとね、この','画面を見て').forEach(emit);await settle();
      assert.deepEqual(who(),[['QuietCurie','あとね、この'],['SunnyEuler','画面を見て']]);
    """,
    "switched after a short pause": """
      for(const [i,pause] of [15,30,45].entries()){
        front='QuietCurie';quiet(80);say();quiet(5);front='SunnyEuler';quiet(pause-5);say();quiet();
        recognize('One.','Two.').forEach(emit);await settle();
        // Agents are sent to independently, so only the pairs are fixed, not the order.
        assert.deepEqual(who().slice(2*i).sort(),[['QuietCurie','One.'],['SunnyEuler','Two.']]);
      }
    """,
    "click between two agents": """
      say();quiet(20);frames(3,1);front='SunnyEuler';quiet(10);say();quiet();
      recognize('One.','Two.').forEach(emit);await settle();
      assert.deepEqual(who(),[['QuietCurie','One.'],['SunnyEuler','Two.']]);
    """,
    "click without speech": """
      say();quiet(20);front='SunnyEuler';frames(3,1);quiet();
      recognize('One.').forEach(emit);await settle();
      assert.deepEqual(who(),[['QuietCurie','One.']]);
    """,
    "no real pause": """
      say();front='SunnyEuler';quiet(5);say();quiet();
      recognize('One.').forEach(emit);await settle();
      assert.deepEqual(who(),[['QuietCurie','One.']]);
    """,
    "pause without a switch": """
      say();quiet(45);say();quiet();
      recognize('One.').forEach(emit);await settle();
      assert.deepEqual(who(),[['QuietCurie','One.']]);
    """,
    "switched twice": """
      say();quiet(60);front='SunnyEuler';say();quiet(60);front='BoldBohr';say();quiet();
      front='QuietCurie';quiet(5);
      recognize('One.','Two.','Three.').forEach(emit);await settle();
      assert.deepEqual(who(),[['QuietCurie','One.'],['SunnyEuler','Two.'],['BoldBohr','Three.']]);
    """,
    "switched twice while talking": """
      say(20);front='SunnyEuler';say(5);front='BoldBohr';say(20);quiet();
      recognize('Check the build').forEach(emit);await settle();
      assert.deepEqual(who(),[['QuietCurie','Check the build']]);
    """,
    "click of the switch": """
      frames(3,1);quiet(8);front='SunnyEuler';say();quiet();
      recognize('Check the build').forEach(emit);await settle();
      assert.deepEqual(who(),[['SunnyEuler','Check the build']]);
    """,
    "no agent in front": """
      front='nobody';say();quiet();
      recognize('Keep this').forEach(emit);await settle();
      assert.deepEqual(who(),[]);assert.equal(promptInput.value,'Keep this');
      front='SunnyEuler';enter();
      assert.deepEqual([submitted,promptInput.value,get('promptVoiceRefusal').hidden],[[],'Keep this',false]);
      front='nobody';enter();
      assert.deepEqual(submitted,[['nobody','Keep this']]);
      // The next pane has no agent either, and keeps its own words.
      front='another';say();quiet();
      recognize('And this').forEach(emit);await settle();enter();
      assert.deepEqual(submitted.at(-1),['another','And this']);
    """,
    "agent gone": """
      say();quiet();const events=recognize('Keep this');
      front='SunnyEuler';agents.QuietCurie.running=false;
      events.forEach(emit);await settle();
      assert.deepEqual(who(),[]);assert.equal(promptInput.value,'Keep this');
      // Tab reaches the editor without a click or an edit.
      enter();
      assert.deepEqual([submitted,promptInput.value,get('promptVoiceRefusal').hidden],[[],'Keep this',false]);
      assert.equal(get('promptVoiceRefusalMsg').textContent,'Not sent. The recipient changed from QuietCurie to SunnyEuler. To send to SunnyEuler, click the text box, then press Enter.');
      say();quiet();recognize('Still here').forEach(emit);await settle();
      assert.deepEqual(who(),[['SunnyEuler','Still here']]);
    """,
    "refused send": """
      outcome='refused';say();quiet();recognize('Keep this').forEach(emit);await settle(80);
      assert.equal(promptInput.value,'Keep this');
      outcome='accepted';promptInput.value='';say();quiet();recognize('Again').forEach(emit);await settle();
      assert.deepEqual(who().at(-1),['QuietCurie','Again']);
    """,
}


def run(scenario, body, saved='{"oc-voice-follow-pane":"1"}'):
    result = subprocess.run(["node", "-e", HARNESS.replace("%s", body), scenario, saved, sys.executable, GATEWAY],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_speech_goes_to_the_pane_it_began_in(scenario):
    run(scenario, SCENARIOS[scenario])


TWO = """
  answers={QuietCurie:['Old part.','Build passed.'],SunnyEuler:['Tests passed.']};
  agents.QuietCurie.act_state='wait';
  say();quiet(60);front='SunnyEuler';say();quiet();
  const events=recognize('One.','Two.');
  emit({generation:generation(),hearing:1});
  events.forEach(emit);await settle();
  // Nobody starts to read while the person is still being heard.
  tick();assert.deepEqual(spoken(),[]);
  emit({generation:generation(),hearing:null});
  const mine=[];
  for(let i=0;i<6;i++){tick();await settle(5);finish();}
"""


def test_every_reply_is_read_with_the_name_of_its_agent():
    run("b", TWO + """
      // Replies of two agents may arrive in either order. Each change of agent is named.
      const all=spoken().join(' | ');
      assert.ok(['SunnyEuler. Tests passed. | QuietCurie. Old part. | Build passed.',
        'QuietCurie. Old part. | Build passed. | SunnyEuler. Tests passed.',
        'QuietCurie. Old part. | SunnyEuler. Tests passed. | QuietCurie. Build passed.'].includes(all),all);
    """)


def test_dictation_can_take_over_while_a_reply_is_read():
    run("b", """
      answers={QuietCurie:['Build passed.']};
      say();quiet();recognize('Check the build').forEach(emit);await settle();
      tick();await settle(5);
      assert.deepEqual(spoken(),['QuietCurie. Build passed.']);
      click('Dict');
      assert.equal(get('voiceDict')['aria-pressed'],'true');
      assert.equal(get('voiceDock')['data-converse'],false);
    """)


def test_turned_off_keeps_one_agent():
    run("off", """
      say();quiet();
      assert.ok(!ws.sent.some(s=>typeof s==='string'&&s.startsWith('mark:')));
      front='SunnyEuler';say(1);
      assert.equal(get('voiceDict')['aria-pressed'],'true');
    """, '{"oc-voice-follow-pane":"0"}')


@pytest.mark.parametrize("follows", ["1", "0"])
def test_words_one_agent_refused_are_not_sent_to_another(follows):
    run("refused", """
      outcome='refused';say();quiet();recognize('Keep this').forEach(emit);await settle(80);
      assert.equal(promptInput.value,'Keep this');
      front='SunnyEuler';enter();
      assert.deepEqual([submitted,promptInput.value,get('promptVoiceRefusal').hidden],[[],'Keep this',false]);
      front='QuietCurie';enter();
      assert.deepEqual(submitted,[['QuietCurie','Keep this']]);
    """, '{"oc-voice-follow-pane":"%s"}' % follows)


DICTATION = """
      const text=value=>emit({generation:generation(),text:value}),end=()=>emit({generation:generation(),finished:true});
      const press=()=>{enter();end()},pointer=target=>on.pointerdown({target}),button={closest:()=>null};
      click('Dict');
"""
OLDER = """click('Close');global.fetch=async()=>({ok:true,json:async()=>({ticket:'sample'})});
      click('Start');await settle();emit({ready:'MLX'});click('Dict');"""


@pytest.mark.parametrize("words", [
    "promptBusy=true;say(10);promptBusy=false;",
    "promptFiles.pending=true;say(10);promptFiles.pending=false;",
    "say(10);text('Mine.');pointer(button);sendPrompt();end();submitted.length=0;now+=2000;say(10);",
    "pointer(button);say(10);",
    OLDER + "say(10);",
], ids=["during another send", "while a file is read", "after the send button", "right after a click", "older gateway"])
def test_dictated_words_stay_with_the_agent_they_were_said_to(words):
    run("dictation", DICTATION + words + """
      front='SunnyEuler';quiet();text('Yours.');press();
      assert.deepEqual([submitted,promptInput.value,get('promptVoiceRefusal').hidden],[[],'Yours.',false]);
      front='QuietCurie';press();
      assert.deepEqual(submitted,[['QuietCurie','Yours.']]);
    """)


def test_the_sound_of_a_click_is_not_speech_to_an_agent():
    run("click", DICTATION + """
      pointer(button);say(5);quiet(5);front='SunnyEuler';now+=2000;say(10);text('Yours.');press();
      assert.deepEqual(submitted,[['SunnyEuler','Yours.']]);
    """)


def test_a_noise_on_an_older_gateway_does_not_stop_another_draft():
    """That gateway never says that a sound brought no words."""
    run("noise", DICTATION + OLDER + """
      say(10);front='SunnyEuler';promptInput.value='From the history';enter();
      assert.deepEqual(submitted,[['SunnyEuler','From the history']]);
    """)


def test_each_agent_gets_the_guidance_once():
    run("guidance", """
      const texts=[],send=sendPreparedPrompt;
      global.sendPreparedPrompt=(targets,text)=>{texts.push([targets[0].name,text.includes('Converse mode:')]);return send(targets,text)};
      say();quiet(60);front='SunnyEuler';say();quiet();
      recognize('One.','Two.').forEach(emit);await settle(80);
      say();quiet();recognize('Three.').forEach(emit);await settle(80);
      assert.deepEqual(texts.sort(),[['QuietCurie',true],['SunnyEuler',false],['SunnyEuler',true]]);
    """)


def test_an_agent_on_another_machine_is_not_followed():
    run("remote agent", """
      click('Dict');await settle();
      const tab={name:'FarFermi',machine:'peer',key:'FarFermi@peer',agent:{name:'FarFermi',running:true,program:'claude',agent_id:9,peer_id:'peer'}};
      global.peerAgentId=id=>id;global.voicePeerIdentity=()=>({mail_instance_id:'a'});
      global.activeRemoteTab=()=>tab;
      click('Talk');emit({tts:'ready',epoch:generation()});await settle();
      assert.equal(get('voiceTalk')['aria-pressed'],'true');
      const from=ws.sent.length;say();quiet();
      assert.ok(!ws.sent.slice(from).some(s=>typeof s==='string'&&s.startsWith('mark:')));
      // It keeps this agent, so another pane ends the conversation.
      global.activeRemoteTab=()=>null;front='SunnyEuler';say(1);
      assert.equal(get('voiceDict')['aria-pressed'],'true');
      // Picked as the recipient, it needs no pane of its own to get the words that came back.
      Object.assign(promptRecipients,{hasRemote:()=>true,selectedParties:()=>[{isLocal:false}]});
      global.remoteTabForParty=()=>tab;
      click('Talk');emit({tts:'ready',epoch:generation(),marks:true});await settle();
      promptFiles.choosing=true;emit({generation:generation(),text:'Keep this'});
      assert.equal(promptInput.value,'Keep this');enter();
      assert.deepEqual(submitted,[['SunnyEuler','Keep this']]);
    """, "{}")


def test_voice_on_another_machine_is_not_followed():
    run("remote voice", """
      assert.equal(get('voiceTalk')['aria-pressed'],'true');
      say();quiet();
      assert.ok(ws.sent.some(s=>typeof s==='number'));
      assert.ok(!ws.sent.some(s=>typeof s==='string'&&s.startsWith('mark:')));
    """, '{"oc-voice-machine":"peer"}')


def test_gateway_adds_nothing_without_a_mark():
    turns = voice_gateway.Turns()
    for _ in range(30):
        turns.add(True, bytes(640))
    for _ in range(80):
        turns.add(False, bytes(640))
    assert turns.advance() and turns.hearing is None
    turns.resolve({"generation": 0, "text": "hello"})
    assert turns.advance() == {"generation": 0, "text": "hello"}


def speak(turns, *spans):
    """Feed numbered frames. Return the frames the recognizer got, turn by turn."""
    count, heard = 0, []
    for voiced, frames, mark in spans:
        turns.mark = mark
        for _ in range(frames):
            turns.add(voiced, count.to_bytes(4, "big") + bytes(636))
            count += 1
            while item := turns.advance():
                if not isinstance(item, dict):
                    pcm = item.partition(b"\n")[2]
                    heard.append([int.from_bytes(pcm[i:i + 4], "big") for i in range(0, len(pcm), 640)])
                    turns.resolve({"generation": 0, "text": "done"})
    return heard


@pytest.mark.parametrize("pause", [15, 30, 45])
def test_a_split_loses_no_sound(pause):
    first, second = speak(voice_gateway.Turns(), (True, 30, 1), (False, pause, 1), (True, 30, 2), (False, 80, 2))
    start = 30 + pause
    assert first == list(range(start - 10))
    # The second turn begins 0.2 s before its first sound and misses nothing.
    assert second[:41] == list(range(start - 10, start + 31))


@pytest.mark.parametrize("pause", [5, 15, 45, 60])
def test_the_same_recipient_splits_as_without_one(pause):
    spans = [(True, 30), (False, pause), (True, 2), (False, 8), (True, 30), (False, 80)]
    assert speak(voice_gateway.Turns(), *[(*s, None) for s in spans]) \
        == speak(voice_gateway.Turns(), *[(*s, 7) for s in spans])


@pytest.mark.parametrize("saved, follows", [
    ("{}", "true"), ('{"oc-voice-follow-pane":"0"}', "false"), ('{"oc-voice-follow-pane":"1"}', "true"),
    # Both plans of the trial version mean on and its empty value means off, until the person chooses.
    ('{"oc-voice-follow":"a"}', "true"), ('{"oc-voice-follow":"b"}', "true"), ('{"oc-voice-follow":""}', "false"),
    ('{"oc-voice-follow":"b","oc-voice-follow-pane":"0"}', "false"),
    ('{"oc-voice-follow":"","oc-voice-follow-pane":"1"}', "true"),
])
def test_following_is_a_setting(saved, follows):
    run("setting", """
      const toggle=get('voiceFollow');
      assert.equal(toggle.checked,%s);
      say();assert.equal(ws.sent.some(s=>typeof s==='string'&&s.startsWith('mark:')),toggle.checked);
      const talking=()=>get('voiceTalk')['aria-pressed'];
      assert.equal(talking(),'true');
      // Turning it off ends a conversation that follows the pane, and is saved.
      const followed=toggle.checked;
      toggle.checked=false;toggle.onchange();
      assert.deepEqual([talking(),saved.get('oc-voice-follow-pane')],[followed?'false':'true','0']);
    """ % follows, saved)


@pytest.mark.parametrize('then, left', [
    ("emit(words);sendPrompt({fromEnter:true});", [[], 'Check the build']),
    ("sendPrompt({fromEnter:true});emit(words);", [[], 'Check the build']),
    # Only the keys were heard: a draft goes to the pane it is sent at.
    ("promptInput.value='Fix it';sendPrompt({fromEnter:true});", [[['SunnyEuler', 'Fix it']], '']),
])
def test_a_short_word_right_after_a_key_stays_with_the_pane_it_was_said_at(then, left):
    run('place', """
        click('Dict');
        on.keydown({key:'ArrowDown'});
        say(20);
        front='SunnyEuler';
        quiet(80);
        const words={generation:generation(),text:"Check the build"};
        """ + then + """
        emit({generation:generation(),finished:true});await settle();
        assert.deepEqual([submitted,promptInput.value],""" + json.dumps(left) + """);
    """)


@pytest.mark.parametrize('busy', ['promptBusy', 'promptFiles.pending'])
def test_words_said_while_a_prompt_is_on_its_way_stay_with_their_agent(busy):
    run("busy", f"""
      click('Dict');{busy}=true;say(20);{busy}=false;front='SunnyEuler';
      emit({{generation:generation(),text:'Keep this'}});enter();emit({{generation:generation(),finished:true}});
      assert.deepEqual([submitted,promptInput.value,get('promptVoiceRefusal').hidden],[[],'Keep this',false]);
    """)


# Words said at one or both of two agents, kept in one editor.
HERE, THERE = "front='SunnyEuler';", "front='QuietCurie';"
TEXT = "emit({generation:generation(),text:'%s'});"
DICTATED = "%s say(10);" + TEXT
RETURNED = """click('Talk');emit({tts:'ready',epoch:generation()});%s say();quiet();events=recognize('%s');quiet(5);
      agents[front].running=false;events.forEach(emit);await settle();agents[front].running=true;"""
MIXED_WORDS = """
      let events;
      const settled=()=>emit({generation:generation(),finished:true}),press=()=>{enter();settled()};
      const choose=(...names)=>{promptRecipients.names=names;promptRecipientRevision++};
      click('Dict');
"""
# A noise beside earlier words, then speech at the other agent.
NOISE = DICTATED % (HERE, "Mine.") + "say(5);" + THERE + "quiet(80);say(10);" + HERE
# The recipient chosen for the first words is removed again.
REMOVED = "choose('SunnyEuler');" + DICTATED % (HERE, "Mine.") + "choose();" + DICTATED % (THERE, "Yours.")


@pytest.mark.parametrize("words", [
    DICTATED % (THERE, "Yours.") + DICTATED % (HERE, "Mine."),
    DICTATED % (HERE, "Mine.") + THERE + "say(10);" + HERE + TEXT % "Yours.",
    DICTATED % (HERE, "Mine.") + THERE + "say(10);" + HERE + "enter();" + TEXT % "Yours." + "settled();",
    DICTATED % (HERE, "Mine.") + THERE + "say(10);" + HERE + "sendPrompt();" + TEXT % "Yours." + "settled();",
    RETURNED % (THERE, "Yours.") + RETURNED % (HERE, "Mine."),
    DICTATED % (THERE, "Yours.") + RETURNED % (HERE, "Mine."),
    NOISE + TEXT % "Yours.",
    NOISE + "enter();" + TEXT % "Yours." + "settled();",
    REMOVED,
    REMOVED + DICTATED % ("front='BoldBohr';", "Theirs."),
], ids=["dictated at both", "back before the words arrived", "arrived after Enter", "arrived after the send button",
        "returned from both", "returned after dictation", "after a noise", "after a noise and Enter",
        "after a removed recipient", "after a removed recipient, three agents"])
def test_words_for_two_agents_wait_for_a_choice(words):
    run("two agents", MIXED_WORDS + words + HERE + """
      assert.deepEqual(submitted,[]);
      const both=promptInput.value;
      assert.ok(both.includes('Yours.')&&both.includes('Mine.'),both);
      press();
      assert.deepEqual([submitted,promptInput.value,get('promptVoiceRefusal').hidden],[[],both,false]);
      assert.equal(get('promptVoiceRefusalMsg').textContent,'Not sent. You switched agents after speaking. To send to SunnyEuler, click the text box, then press Enter.');
      // The other agent does not get them all either.
      front='QuietCurie';press();assert.deepEqual(submitted,[]);
      // A click in the editor chooses the agent in front.
      front='SunnyEuler';on.pointerdown({target:promptInput});press();
      assert.deepEqual([submitted,get('promptVoiceRefusal').hidden],[[['SunnyEuler',both]],true]);
    """)


@pytest.mark.parametrize("words", [
    DICTATED % (HERE, "Mine.") + RETURNED % (HERE, "More."),
    RETURNED % (HERE, "Mine.") + RETURNED % (HERE, "More."),
    # A noise at the other agent brings no words.
    DICTATED % (HERE, "Mine.") + THERE + "say(10);",
    DICTATED % (HERE, "Mine.") + THERE + "say(10);quiet(400);" + DICTATED % (HERE, "More."),
    # A chosen recipient gets them all.
    "choose('SunnyEuler');" + DICTATED % (HERE, "Mine.") + DICTATED % (THERE, "More."),
    "choose('SunnyEuler');" + DICTATED % (HERE, "Mine.") + "choose();" + DICTATED % (HERE, "More."),
], ids=["dictated and returned", "returned twice", "noise at the other agent", "more after a noise", "chosen recipient",
        "removed recipient"])
def test_words_for_one_agent_are_sent_at_once(words):
    run("one agent", MIXED_WORDS + words + HERE + """
      const draft=promptInput.value;press();
      assert.deepEqual(submitted,[['SunnyEuler',draft]]);
    """)


def test_words_after_a_sent_draft_stay_with_their_agent():
    run("after a sent draft", MIXED_WORDS + DICTATED % (HERE, "Mine.") + "sendPrompt();settled();"
        + THERE + "say(10);" + HERE + TEXT % "Yours." + """press();
      assert.deepEqual([submitted,promptInput.value,get('promptVoiceRefusal').hidden],
        [[['SunnyEuler','Mine.']],'Yours.',false]);
    """)
