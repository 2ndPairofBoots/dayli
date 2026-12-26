import test from 'node:test'
import assert from 'node:assert/strict'
import { mergeTracking, identityBreaks, sameShot } from '../identity-review.js'
import { buildWallMaps } from '../pool-auto.js'
import { validLane } from '../lane-map.js'
import { nationals, focusTrack } from '../nationals.js'

const frames = Array.from({length: 12}, (_,i) => ({t:i/30, pts:i/30}))
const preset = frames.map(f => ({...f,head:[0.2,0.45],d:3,score:1}))
test('Appearance search uses references in the same shot in both directions', () => {
  assert.equal(sameShot(4,5,[5]), false)
  assert.equal(sameShot(5,4,[5]), false)
  assert.equal(sameShot(5,6,[5,8]), true)
})
test('Forward correction keeps an unsupported gap empty until the next shot', () => {
  const rows = []
  rows[3] = {head:[0.5,0.45], identityStops:[{frame:4,reason:'ambiguous'}]}
  const merged = mergeTracking(frames, rows, [{f:3}], [2,8], preset)
  assert.deepEqual(merged[2],preset[2])
  assert.deepEqual(merged[3].head,[0.5,0.45])
  assert.deepEqual(merged.slice(4,8),frames.slice(4,8))
  assert.deepEqual(merged[8],preset[8])
  assert.equal(identityBreaks({frames:merged})[0].frame,4)
  merged[4].head = [.5,.5]
  assert.deepEqual(identityBreaks({frames:merged}),[])
})
test('Reverse correction and cut edits do not leak earlier cap or distance estimates', () => {
  const rows = []
  rows[6] = {head:[.6,.5],identityStops:[{frame:5,reason:'occluded'},{frame:7,reason:'edge'}]}
  const result = mergeTracking(frames,rows,[{f:6,both:true}],[2,8],preset)
  assert.deepEqual(result.slice(2,6),frames.slice(2,6))
  assert.deepEqual(result[1],preset[1])
  assert.deepEqual(identityBreaks({frames:result}).map(row=>row.frame),[5,7])
  assert.deepEqual(mergeTracking(frames,[],[],[],preset),preset)
  assert.deepEqual(mergeTracking(frames,[],[{f:6,both:true}],[6],preset)[5],preset[5])
})
test('Nationals refresh cannot restore a preset crop after the selected swimmer is lost', () => {
  for (const both of [false, true]) {
    const s = nationals()
    const preset = s.frames
    const anchor = { f:2128, head:[.24,.38], both }
    const rows = []
    rows[anchor.f] = { head:anchor.head, origin:'Manual', seg:anchor.f }
    s.anchors = [anchor]
    const cuts = s.events.filter(e => e.type === 'Cut').map(e => e.f)
    s.frames = mergeTracking(preset, rows, s.anchors, cuts, preset)
    focusTrack(s)
    assert.deepEqual(s.frames[2128].focus, anchor.head)
    assert.equal(s.frames[2141].focus, undefined)
    assert.ok(s.frames.slice(2129,2796).every(f => !f.focus))
    assert.equal(s.frames.slice(2096,2128).some(f => f.focus), !both)
    assert.deepEqual(s.frames[4047].focus, preset[4047].focus)
  }
})
test('Weak or missing scores and new identity runs cannot support a selected scale', () => {
  const s = {course:50,race:100,unit:'m',startSide:'left',events:[],anchors:[{f:0,autoLane:true}],
    frames:frames.map(f=>({...f,head:[.25,.5],seg:0,origin:'Template match',score:.8,
      laneGuide:[[.1,.4],[.5,.4],[.5,.6],[.1,.6]],
      laneWall:{wall:'left',ropes:5,residual:1,points:[[.1,.2],[.5,.2],[.5,.8],[.1,.8]]}}))}
  assert.equal(buildWallMaps(s).size,12)
  s.frames[4].score=.65
  delete s.frames[5].score
  s.frames[6].origin='Local match'
  s.frames[6].score=.58
  s.frames.slice(10).forEach(f=>{f.seg=10})
  assert.deepEqual([...buildWallMaps(s).keys()],[0,1,2,3,7,8,9])
  assert.equal(validLane({a:0,b:5,points:[null,null,null,null]},50),false)
})
