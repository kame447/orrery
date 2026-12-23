"""One new mail must not read the position of every mail row: that froze a long list."""
import pytest

from test_conversation_review_regressions import cockpit, open_agents_fixture

SEND = """((count)=>{const names=['Alfa','Bravo','Carol','Delta','Echo','Fox'];
  document.dispatchEvent(new CustomEvent('oc:mail',{detail:{messages:Array.from({length:count},()=>{
    const id=(window.mailId=(window.mailId||0)+1);
    return {id,ts:1700000000+id,sender:names[id%6],recipients:[{name:names[(id+1+(id>>3)%4)%6],kind:'to'}],
      subject:'Subject '+id,excerpt:'Excerpt '+id};})}}));})"""
# Which rows and groups move for one new mail, found the long way and as the list does it.
AT_VIEW = """(()=>{const view=document.querySelector('.mailview-list').getBoundingClientRect();
  return [...document.querySelectorAll('.mail-assignee,.mail-assignment')].filter(node=>{
    const r=node.getBoundingClientRect();return r.bottom>=view.top&&r.top<=view.bottom})})()"""


@pytest.mark.parametrize("view", ["timeline", "recipient"])
def test_a_new_mail_reads_only_rows_near_the_view(cockpit, view):
    client = cockpit[2]
    client.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "no-preference"}])
    js, wait = open_agents_fixture(cockpit, {"Example": "codex"})
    js(f"localStorage.setItem('oc-mail-view','{view}');"
       "document.dispatchEvent(new CustomEvent('oc:prefs-changed',{detail:{keys:['oc-mail-view']}}))")
    js(SEND + "(600)")
    wait("document.querySelectorAll('.mail-assignment').length>500")
    pause = lambda: js("new Promise(done=>setTimeout(done,700))")
    for place in ("0", ".5", "1"):
        js(f"window.list=document.querySelector('.mailview-list');list.scrollTop=(list.scrollHeight-list.clientHeight)*{place}")
        pause()
        # Every node at the view that still is at the view's list after the mail has moved or stayed.
        js(f"""window.expected={AT_VIEW};window.before=new Map(expected.map(n=>[n,n.getBoundingClientRect().top]));
          window.reads=0;window.read=window.read||Element.prototype.getBoundingClientRect;
          Element.prototype.getBoundingClientRect=function(){{if(this.matches('.mail-assignment'))reads++;return read.call(this)}}""")
        js(SEND + "(1)")
        moved = js("""Element.prototype.getBoundingClientRect=read,(()=>{
          const animated=new Set(document.getAnimations().map(a=>a.effect.target));
          return [reads,expected.filter(n=>{if(!n.isConnected)return false;
            const delta=Math.abs(before.get(n)-(n.getBoundingClientRect().top));
            // still away from where it was, with no animation on it or on its group
            return delta>1&&!animated.has(n)&&!animated.has(n.parentElement.closest('.mail-assignee'))}).length]})()""")
        assert moved[0] < 200, (place, moved)
        assert moved[1] == 0, (place, moved)
        pause()
