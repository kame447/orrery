"""In Converse that follows the pane, words go out while any agent's reply is read aloud."""
import pytest

from test_voice_follow import run

# Three replies wait while the person talks. The page starts to read at the
# same moment as the new words are recognized.
BUSY = """
  answers={QuietCurie:['First.','Second.','Third.']};
  say();quiet();recognize('Go').forEach(emit);
  emit({generation:generation(),hearing:1});await settle();
  assert.deepEqual([sent.length,spoken()],[1,[]]);
  const speak=async name=>{
    answers={};front=name;say();quiet();
    const events=recognize('New words');
    events.forEach(emit);emit({generation:generation(),hearing:null});tick();await settle();
  };
"""


@pytest.mark.parametrize("name", ["SunnyEuler", "QuietCurie"])
def test_words_do_not_wait_for_replies_being_read(name):
    run("send", BUSY + """
      await speak('%s');
      assert.equal(spoken().length,1);
      assert.deepEqual(who().slice(1),[['%s','New words']]);
      // The replies are still read to the end, and nothing is sent twice.
      for(let i=0;i<4;i++){finish();tick();await settle(5);}
      assert.deepEqual([spoken().length,sent.length],[3,2]);
    """ % (name, name))


@pytest.mark.parametrize("front", ["true", "false"])
def test_a_refusal_during_work_is_tried_again_before_the_work_ends(front):
    run("refused", """
      agents.SunnyEuler.act_state='work';
      const tries=[];
      global.sendPreparedPrompt=async([record],text,a,b,c,d,e,steer)=>{
        tries.push([record.name,steer?'steer':'queue']);
        return [tries.length<2?{status:'refused',reason:'editor-not-ready'}:{status:'accepted'}];
      };
      front='SunnyEuler';say();quiet();const events=recognize('New words');
      if(!%s)front='QuietCurie';
      quiet(1);events.forEach(emit);await settle();
      for(let i=0;i<5;i++){now+=1000;await settle(10);}
      assert.deepEqual(tries.map(x=>x[0]),['SunnyEuler','SunnyEuler']);
      assert.deepEqual(tries[1],['SunnyEuler','queue']);
    """ % front)


@pytest.mark.parametrize("front", ["true", "false"])
@pytest.mark.parametrize("reason", ["steer-unavailable", "steer-state-changed"])
def test_busy_hermes_waits_for_idle_before_one_normal_send(front, reason):
    run("refused", """
      Object.assign(agents.SunnyEuler,{program:'hermes',act_state:'work'});
      global.composerVocabulary=name=>({program:agents[name].program});
      STEER_PROGRAMS.add('hermes');
      const normal=[];
      let attempts=0;
      global.sendPreparedPrompt=async([record],text,a,b,c,d,e,steer)=>{
        if(steer){
          attempts++;
          if(!%s){front='QuietCurie';quiet(1);}
          return [{status:'refused',reason:'%s'}];
        }
        normal.push([record.name,text.split(' [Voice ')[0]]);
        return [{status:'accepted'}];
      };
      front='SunnyEuler';say();quiet();recognize('New words').forEach(emit);await settle();
      for(let i=0;i<5;i++){now+=1000;await settle(10);}
      assert.equal(attempts,1);
      assert.deepEqual(normal,[]);
      agents.SunnyEuler.act_state='wait';
      for(let i=0;i<5;i++){now+=1000;await settle(10);}
      assert.deepEqual(normal,[['SunnyEuler','New words']]);
    """ % (front, reason))


def test_words_that_wait_are_visible_and_go_once_the_work_ends():
    run("wait", """
      // This terminal cannot take a turn while it works.
      global.composerVocabulary=()=>({program:'other'});
      agents.QuietCurie.act_state='work';
      say();quiet();recognize('New words').forEach(emit);await settle();
      tick();await settle();
      assert.deepEqual([get('voiceStatus').textContent,sent.length],['Thinking',0]);
      agents.QuietCurie.act_state='wait';await settle();tick();
      assert.deepEqual(who(),[['QuietCurie','New words']]);
    """)
