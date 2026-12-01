"""Circle/segment clipping used by the Mini Graph, without a browser."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


VIEW = (Path(__file__).resolve().parents[1] / 'orrery_view.js').read_text()
NODE = shutil.which('node')


def run_cases(cases):
    if not NODE:
        pytest.skip('node not installed')
    # Execute the production pure helpers, not a Python reimplementation.
    helpers = VIEW[VIEW.index('function clipMiniSegment('):VIEW.index('function commPathBetween(')]
    script = (
        'const MINI_PORTRAIT_CLEARANCE=17;\n' + helpers
        + """
const cases=JSON.parse(process.argv[1]);
const point=([x,y])=>({x,y});
const result=cases.map(({from,to,centers,radius,scale})=>{
  const a=point(from),b=point(to),positions=new Map(centers.map((p,i)=>[i,point(p)]));
  const d=scale===undefined?clipMiniSegment(a,b,positions,radius):
    miniVisibleEdgePath({point:t=>({x:a.x+(b.x-a.x)*t,y:a.y+(b.y-a.y)*t})},
      positions,{nodeScale:scale});
  return d?d.split(' M ').map(part=>part.replace(/^M /,'').split(/ L | /).map(Number)):[];
});
console.log(JSON.stringify(result));
"""
    )
    result = subprocess.run([NODE, '-e', script, json.dumps(cases)], text=True,
                            capture_output=True, check=True, timeout=10)
    return json.loads(result.stdout)


@pytest.mark.parametrize('name,from_,to,centers,radius,expected', [
    ('no-circle', (0,0), (10,0), [], 2, [[0,0,10,0]]),
    ('miss', (0,0), (10,0), [(5,3)], 2, [[0,0,10,0]]),
    ('tangent', (0,0), (10,0), [(5,2)], 2, [[0,0,10,0]]),
    ('crossing', (0,0), (10,0), [(5,0)], 2, [[0,0,3,0],[7,0,10,0]]),
    ('start-inside', (0,0), (10,0), [(1,0)], 2, [[3,0,10,0]]),
    ('end-inside', (0,0), (10,0), [(9,0)], 2, [[0,0,7,0]]),
    ('both-inside', (0,0), (10,0), [(5,0)], 6, []),
    ('zero-length', (5,0), (5,0), [(5,0)], 2, []),
    ('zero-length-outside', (5,0), (5,0), [], 2, []),
    ('overlapping-circles', (0,0), (12,0), [(7,0),(4,0)], 3, [[0,0,1,0],[10,0,12,0]]),
    ('disjoint-circles', (0,0), (12,0), [(9,0),(3,0)], 1, [[0,0,2,0],[4,0,8,0],[10,0,12,0]]),
    ('cover-by-union', (0,0), (10,0), [(2,0),(7,0)], 3, []),
    ('touching-intervals', (0,0), (10,0), [(3,0),(7,0)], 2, [[0,0,1,0],[9,0,10,0]]),
    ('outside-segment', (0,0), (10,0), [(-3,0),(13,0)], 2, [[0,0,10,0]]),
    ('reverse', (10,0), (0,0), [(5,0)], 2, [[10,0,7,0],[3,0,0,0]]),
    ('offset-lane', (0,3), (10,3), [(5,0)], 5, [[0,3,1,3],[9,3,10,3]]),
    ('diagonal', (0,0), (6,8), [(3,4)], 2, [[0,0,1.8,2.4],[4.2,5.6,6,8]]),
    ('vertical', (-2,-5), (-2,5), [(-2,0)], 2, [[-2,-5,-2,-2],[-2,2,-2,5]]),
])
def test_segment_clip(name, from_, to, centers, radius, expected):
    actual, = run_cases([{'from': from_, 'to': to, 'centers': centers, 'radius': radius}])
    assert len(actual) == len(expected), name
    for actual_part, expected_part in zip(actual, expected):
        assert actual_part == pytest.approx(expected_part), name


@pytest.mark.parametrize('scale', [.7, 1, 1.6])
def test_visible_path_uses_layout_node_scale(scale):
    actual, = run_cases([{'from':(0,0), 'to':(100,0), 'centers':[(0,0),(100,0)], 'scale':scale}])
    assert len(actual) == 1
    assert actual[0] == pytest.approx([17*scale,0,100-17*scale,0])


def test_indexed_geometry_and_cache_match_full_scan():
    if not NODE:
        pytest.skip('node not installed')
    helpers = VIEW[VIEW.index('function buildMiniSpatialIndex('):VIEW.index('function renderMailFocus(')]
    script = 'const MINI_PORTRAIT_CLEARANCE=17;\n' + helpers + """
const assert=require('node:assert/strict');
let seed=13579;
const random=()=>{seed=(seed*1664525+1013904223)>>>0;return seed/4294967296;};
for(let trial=0;trial<150;trial++){
  const positions=new Map(Array.from({length:100},(_,i)=>[i,{x:random()*1000-500,y:random()*1000-500}]));
  const index=buildMiniSpatialIndex(positions);
  const from={x:random()*500,y:random()*500},to={x:random()*500,y:random()*500};
  assert.equal(clipMiniSegment(from,to,positions,17,index),clipMiniSegment(from,to,positions,17));
}
const a={name:'A',x:0,y:0},b={name:'B',x:100,y:0},obstacle={name:'C',x:50,y:100};
const positions=new Map([[a.name,a],[b.name,b],[obstacle.name,obstacle]]);
for(let i=0;i<30;i++)positions.set(String(i),{x:1000+i,y:1000});
const surface={positions,layoutDimensions:{nodeScale:1,large:false}};
const original=commPathBetween;
let calls=0;
commPathBetween=(...args)=>{calls++;return original(...args);};
const first=makeMiniGeometryResolver(surface)(a,b);
assert.equal(makeMiniGeometryResolver(surface)(a,b),first);
assert.equal(calls,1);
obstacle.y=0;
const blocked=makeMiniGeometryResolver(surface)(a,b);
assert.notEqual(blocked,first);
assert.equal(calls,2);
assert.equal(makeMiniGeometryResolver(surface)(a,b),blocked);
assert.equal(calls,2);
surface.layoutDimensions.nodeScale=.8;
assert.notEqual(makeMiniGeometryResolver(surface)(a,b),blocked);
assert.equal(calls,3);
assert.notEqual(makeMiniGeometryResolver(surface)(a,b,{x:0,y:5}),blocked);
assert.equal(calls,4);
"""
    subprocess.run([NODE,'-e',script],text=True,capture_output=True,check=True,timeout=10)
