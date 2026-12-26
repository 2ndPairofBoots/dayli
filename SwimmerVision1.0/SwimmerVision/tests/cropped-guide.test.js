import test from 'node:test'
import assert from 'node:assert/strict'
import { capGuide } from '../cropped-guide.js'
import { nationals } from '../nationals.js'

const cap = { head: [.4, .5], origin: 'Manual' }
const guide = (frame, height = 500) => capGuide({ frames: [frame] }, 0, height)
const marker = { kind: 'cap', x: 400, y: 250, angle: 0, half: 24 }

test('confirmed caps need neither a scale nor a focus estimate', () => {
  for (const evidence of [
    cap, { origin: 'Reviewed cap' }, { origin: 'Template match', score: .7 },
    { origin: 'Local match', score: .95 },
  ]) {
    assert.deepEqual(guide({ ...cap, ...evidence, focus: [.2, .3], d: 90 }), marker)
  }
})

test('a local normal passes through the cap and ends on the two measured ropes', () => {
  const laneGuide = [[.1, .2], [.9, .52], [.9, .82], [.1, .5]]
  const line = guide({ ...cap, laneGuide })
  assert.equal(line.kind, 'lane')
  const theta = line.angle * Math.PI / 180
  assert.ok(Math.abs(Math.tan(theta) - .2) < 1e-9)
  assert.ok(Math.abs(line.x - 400 + .2 * (line.y - 250)) < 1e-9)
  for (const sign of [-1, 1]) {
    const x = line.x - sign * Math.sin(theta) * line.half
    const y = line.y + sign * Math.cos(theta) * line.half
    assert.ok(Math.abs(y - (.2 * (x - 100) + (sign < 0 ? 100 : 250))) < 1e-9)
  }
})

test('unsupported, crossed, malformed or distant ropes leave just the cap', () => {
  for (const laneGuide of [
    [[.5, .4], [.9, .4], [.9, .6], [.5, .6]],
    [[.1, .4], [.9, .6], [.9, .4], [.1, .6]],
    [[.1, .4], null, [.9, .6], [.1, .6]],
    [[.1, .1], [.9, .1], [.9, .9], [.1, .9]],
    [[.1, .3], [.9, .3], [.9, .45], [.1, .45]],
  ]) assert.deepEqual(guide({ ...cap, laneGuide }), marker)
})

test('weak or missing identity, invalid coordinates and underwater frames abstain', () => {
  for (const invalid of [
    { head: undefined, focus: cap.head }, { head: [NaN, .5] }, { head: [.2, 1.2] },
    { origin: undefined }, { origin: 'Local match' }, { origin: 'Template match', score: .699 },
    { origin: 'Template match', score: .99, ambiguous: true }, { medium: 'Underwater' },
  ]) assert.equal(guide({ ...cap, ...invalid }), null)
  assert.equal(guide(cap, Infinity), null)
  assert.equal(capGuide({ frames: [] }, 0, 500), null)
})

test('no propagation across a stop or a cut, including reverse tracks', () => {
  const match = { ...cap, origin: 'Template match', score: .92 }
  const s = {
    frames: [
      { ...match, seg: 3 }, { ...cap, identityStops: [{ frame: 2, reason: 'ambiguous', candidate: cap }] },
      { focus: cap.head }, { ...match, seg: 1 }, cap,
    ],
    events: [{ f: 3, type: 'Cut' }],
  }
  assert.deepEqual(s.frames.map((_, i) => capGuide(s, i, 500)), [null, marker, null, null, marker])
})

test('nationals never upgrades a crop to a cap or a distance', () => {
  const s = nationals()
  const before = structuredClone(s.frames)
  const guides = s.frames.map((_, i) => capGuide(s, i, 562.5))
  assert.ok(guides.some(Boolean))
  guides.forEach((line, i) => {
    const f = s.frames[i]
    if (!f.head || f.medium === 'Underwater' || f.score < .7) assert.equal(line, null)
    else {
      assert.equal(line.kind, 'cap')
      assert.equal(line.x, f.head[0] * 1000)
      assert.equal(line.y, f.head[1] * 562.5)
      assert.ok(!('d' in line))
    }
  })
  assert.deepEqual(s.frames, before)
})
