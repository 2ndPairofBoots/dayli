import { test } from 'node:test'
import assert from 'node:assert/strict'
import { focusCrop, stabilizeReview } from '../review-motion.js'
import { screenPoses } from '../quality.js'
import { nationals } from '../nationals.js'
import poses from '../inspection.json' with {type:'json'}

function scene() {
  const frames = Array.from({length: 91}, (_, i) => {
    const x = .5 + .002*i + .01*(i%2)
    return { t:i/30, head:[x,.5], radius:.012, score:.95, seg:0, origin:'Template match',
      bodyBox:[x-.19,.43,x+.08,.61], joints:structuredClone(poses[2496]) }
  })
  return { frames, anchors:[{f:0, direction:1}], events:[] }
}

function includesBox(crop, box) {
  return crop.x <= box[0] && crop.y <= box[1] &&
    crop.x + crop.span >= box[2] && crop.y + crop.span >= box[3]
}

test('Sloping ropes and a jittering cap hold a steady lane crop at different frame rates', () => {
  for (const fps of [24, 60]) {
    const frames = Array.from({length: fps * 5}, (_, i) => ({
      t:i/fps, seg:0, origin:'Template match', score:.98, radius:.012,
      head:[.5 + [.01, -.01, 0][i%3], .5 + (i%2)*.012],
      laneGuide:i%4 ? [[0,.31],[1,.53],[1,.69],[0,.47]] : undefined,
    }))
    const views = stabilizeReview({frames, events:[]}).map(f => focusCrop(f, 4))
    const steady = views.slice(fps, -fps)
    for (const {span, x, y} of steady) {
      assert.ok(span >= .52 && span < .6, 'use the lane width at the swimmer, not the slope')
      assert.ok(Math.abs(x + span/2 - .5) < .001)
      assert.ok(Math.abs(y + span/2 - .5) < .004)
    }
    for (const axis of ['span', 'x', 'y']) {
      const values = steady.map(crop => crop[axis])
      assert.ok(Math.max(...values) - Math.min(...values) < .001, axis)
    }
  }
})

test('Repeated pose dropouts cannot pulse the zoom or hide a visible body', () => {
  const s = scene()
  for (const [i, f] of s.frames.entries()) {
    if (i % 9 === 0) {
      delete f.joints
      delete f.bodyBox
    }
  }
  const views = stabilizeReview(s).map(f => focusCrop(f, 5))
  for (const [i, {bodyBox}] of s.frames.entries()) {
    if (bodyBox) assert.ok(includesBox(views[i], bodyBox))
  }
  const spans = views.slice(20, -20).map(v => v.span)
  assert.ok(Math.max(...spans) - Math.min(...spans) < .002)
})

test('A missing or weak observation stays wide, without a snap or a filled cap', () => {
  const s = scene()
  s.frames[45] = {t:1.5, seg:0}
  s.frames[49].score = .4
  const frames = stabilizeReview(s)
  assert.ok(!frames[45].head && !frames[45].crop)
  const views = frames.map(f => focusCrop(f, 5))
  assert.equal(views[45].span, 1)
  assert.equal(views[49].span, 1)
  assert.ok(views[0].span < .55 && views.at(-1).span < .55)
  for (let i = 1; i < views.length; i++) {
    assert.ok(Math.abs(views[i].span - views[i-1].span) < .05)
  }
})

test('Source overlay and follow view keep the selected body through a pan without editing coordinates', () => {
  const s = scene(), original = structuredClone(s)
  const preview = stabilizeReview(s)
  assert.deepEqual(s, original)
  const views = preview.map(f => focusCrop(f, 5))
  for (const [i, crop] of views.entries()) {
    assert.equal(crop.mode, 'pose')
    assert.ok(includesBox(crop, original.frames[i].bodyBox))
    assert.ok(crop.x >= 0 && crop.y >= 0 && crop.x + crop.span <= 1 && crop.y + crop.span <= 1)
    if (i > 0) assert.ok(Math.abs(crop.x - views[i-1].x) < .015)
  }
  assert.deepEqual(focusCrop(preview[50], 3), focusCrop(stabilizeReview(s)[50], 3))
  assert.equal(focusCrop(preview[50], 3, true).span, 1)
  assert.ok(focusCrop(preview[50], 2).span >= .5)
})

test('The camera anticipates contact, widens before a hard cut, and reacquires independently', () => {
  const s = scene()
  s.events.push({ type:'Cut', f:45 }, {type:'Wall', f:74})
  const views = stabilizeReview(s).map(f => focusCrop(f, 5))
  assert.ok(views[39].span > views[25].span)
  assert.deepEqual(views[44], {x:0, y:0, span:1, mode:'wide'})
  assert.deepEqual(views[45], views[44])
  assert.ok(views[69].span > views[60].span)
  assert.ok(views[74].span >= .88)
  s.frames.slice(45).forEach(f => { f.head = [.85,.87] })
  assert.deepEqual(stabilizeReview(s).slice(0,45).map(f=>focusCrop(f,5)), views.slice(0,45))
})

test('Uncertain limbs are withheld from 3D and framing, with the original cap retained', () => {
  const s = scene()
  const rows = s.frames.slice(0,5)
  rows[0].joints[15][3] = .3
  rows[1].joints[4] = null
  rows[2].seg = 123
  rows[3].score = .4
  assert.equal(screenPoses(rows, s.anchors, rows, []), 4)
  for (const row of rows.slice(0,4)) {
    assert.ok(row.head && !row.joints && !row.bodyBox && row.poseIssue)
    assert.ok(focusCrop(row, 5).span >= .85)
  }
  assert.equal(focusCrop(rows[3], 5).span, 1)
  assert.equal(focusCrop({}, 5).span, 1)
  assert.equal(focusCrop(rows[4], 5).mode, 'pose')
})

test('Every reviewed Nationals cut begins in the wide source frame', () => {
  const s = nationals()
  const views = stabilizeReview(s).map(f => focusCrop(f, 3))
  const cuts = s.events.filter(e => e.type === 'Cut')
  assert.equal(cuts.length, 10)
  for (const cut of cuts) {
    assert.equal(views[cut.f-1].span, 1)
    assert.equal(views[cut.f].span, 1)
  }
  assert.ok(views.some(v => v.span < .7))
})

test('Reviewed overhead and side views contain independently read cap points', () => {
  // Hand-read from the decoded 640 × 360 source without overlays or track
  // coordinates. Approximate image locations only, not joint ground truth.
  // Two inspected frames, 1150 and 4241, lacked a clear visible cap.
  const samples = [[2128,349,241], [2293,252,246], [2516,344,251], [2672,432,258],
    [2700,432,257], [4090,267,133], [4332,304,149]]
  const preview = stabilizeReview(nationals())
  const errors = []
  for (const [i,x,y] of samples) {
    const f = preview[i], crop = focusCrop(f, 3)
    assert.ok(includesBox(crop, [x/640, y/360, x/640, y/360]))
    assert.ok(f.head)
    errors.push(Math.hypot(640*f.head[0]-x, 360*f.head[1]-y))
  }
  errors.sort((a,b) => a-b)
  console.log('Nationals cap disagreement at 640 × 360, 7/9 readable, median/max px',
    errors[3].toFixed(1), errors.at(-1).toFixed(1))
})
