import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { breaststrokeReview, paintBreaststroke } from '../breaststroke-review.js'
import { compute } from '../metrics.js'
import { nationals } from '../nationals.js'
import { sample } from '../sample.js'

const review = s => breaststrokeReview(s, compute(s))
const near = (value, target) => assert.ok(Math.abs(value - target) < 1e-7, `${value} vs ${target}`)

test('Huggins: camera gap, submerged cap, pullout kick, emergence and default frame', () => {
  const read = review(nationals())
  assert.equal(read(300).state, 'Unknown')
  assert.match(read(300).evidence, /camera · cap unconfirmed/)
  assert.equal(read(2438).state, 'Underwater')
  assert.equal(read(2490).state, 'Underwater')
  assert.equal(read(2514).state, 'Surface')
  assert.equal(read(2531).state, 'Surface')
  assert.equal(read(4047).state, 'Surface')
  assert.equal(read(4047).row.lap, 4)
  const { row, fix, review: turn } = read(2490)
  assert.equal(read(4047).review, turn)
  assert.deepEqual([turn.lap, turn.a, turn.b], [3, 2348, 2514])
  near(turn.seconds, 166 / 30)
  near(turn.distance, 8.17099567)
  assert.match(fix, /Push-off/)
  assert.deepEqual([row.seconds, row.distance, row.speed], [undefined, undefined, undefined])
})

test('edited breakout uses its own calibration; a missing wall prevents false lap assignment', () => {
  const s = nationals()
  s.events.find(e => e.type === 'Breakout').f = 2515
  const { review: turn } = review(s)(2515)
  near(turn.seconds, 167 / 30)
  assert.equal(turn.distance, null)
  s.events = s.events.filter(e => e.f !== 1238)
  const result = review(s)(2515)
  assert.equal(result.review, undefined)
  assert.equal(result.row, undefined)
  assert.match(result.fix, /Wall/)
})

test('synthetic start times water entry, not the start cue; no push speed for a dive', () => {
  const s = sample()
  assert.equal(review(s), undefined)
  s.stroke = 'Breaststroke'
  const read = review(s)
  const { row } = read(20)
  assert.equal(row.from, 'Water entry')
  near(row.seconds, (108 - 20) / 25)
  near(row.distance, s.frames[108].d - s.frames[20].d)
  assert.equal(row.speed, undefined)
  assert.equal(read(108).state, 'Surface')
})

// Feet leave a 25 yd wall at frame 24. The cap is already 1 yd past the wall;
// it travels at 3 yd/s for 0.5 s, then at 1 yd/s until first head emergence.
function turnClip() {
  return {
    stroke: 'Breaststroke', unit: 'yd', course: 25, race: 50,
    frames: Array.from({ length: 81 }, (_, i) => ({
      t: i / 20, seg: 20, medium: 'Underwater', score: 0.95, origin: 'Template match',
      d: i < 24 ? undefined : i <= 34 ? 26 + (i - 24) * 0.15 : 27.5 + (i - 34) * 0.05,
    })),
    events: [
      { f: 0, type: 'Start' }, { f: 20, type: 'Wall' }, { f: 24, type: 'Push-off' },
      { f: 54, type: 'Breakout' }, { f: 80, type: 'Finish' },
    ],
  }
}

test('post-push speed is an early calibrated cap average, not wall or pullout pace', () => {
  const read = review(turnClip())
  const { row } = read(30)
  near(row.seconds, 1.5)
  near(row.distance, 2.5)
  near(row.speed.speed, 3)
  near(row.speed.seconds, 0.5)
  assert.equal(read(53).state, 'Underwater')
  assert.equal(read(54).state, 'Surface')
  assert.equal(read(65).state, 'Surface')
  assert.notEqual(read(12).state, 'Underwater')
})

test('an incomplete, reversed, weak or discontinuous early track cannot produce speed', () => {
  for (const patch of [
    { d: null }, { d: 22 }, { d: 26.1 }, { score: 0.5 }, { seg: 21 }, { t: 1.9 }, { t: 1.4 },
  ]) {
    const s = turnClip()
    Object.assign(s.frames[30], patch)
    const { row } = review(s)(30)
    assert.equal(row.speed, undefined)
    near(row.seconds, 1.5)
  }
  const s = turnClip()
  s.events.push({ f: 27, type: 'Cut' })
  const { row, review: range } = review(s)(30)
  assert.deepEqual([row.speed, row.distance, row.seconds, range], Array(4).fill(undefined))
})

test('marker time survives missing calibration; incompatible endpoint distances are withheld', () => {
  for (const patch of [{ d: null }, { seg: 23 }, { d: 52 }, { score: 0.5 }, { d: 25 }]) {
    const s = turnClip()
    Object.assign(s.frames[54], patch)
    const { row } = review(s)(33)
    near(row.seconds, 1.5)
    assert.equal(row.distance, undefined)
    near(row.speed.speed, 3)
  }
  const s = turnClip()
  s.frames.forEach(f => delete f.d)
  const { row } = review(s)(30)
  near(row.seconds, 1.5)
  assert.equal(row.speed, undefined)
  assert.equal(row.distance, undefined)
})

test('duplicate or out-of-order phases do not produce measurements', () => {
  for (const extra of [{ type: 'Breakout', f: 50 }, { type: 'Push-off', f: 26 }, { type: 'Turn begins', f: 40 }]) {
    const s = turnClip()
    s.events.push(extra)
    const { row, state, fix } = review(s)(30)
    assert.equal(state, 'Unknown')
    assert.match(fix, /order/)
    assert.deepEqual([row.seconds, row.distance, row.speed], [undefined, undefined, undefined])
  }
})

test('workspace renders real estimates separately, seeks the evidence and resets on race changes', t => {
  const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8')
  const nodes = Object.fromEntries(Array.from(html.matchAll(/id="([^"]+)"/g), m => [m[1], {}]))
  const original = globalThis.document
  globalThis.document = { getElementById: id => nodes[id] }
  t.after(() => { globalThis.document = original })
  const s = nationals(), m = compute(s)
  let selection
  paintBreaststroke(s, m, 4047, (...args) => { selection = args })
  assert.equal(nodes.breaststrokeReview.hidden, false)
  assert.equal(nodes.pulloutState.textContent, 'Surface')
  assert.equal(nodes.pulloutTime.textContent, '—')
  assert.equal(nodes.pulloutSpeed.textContent, '—')
  assert.equal(nodes.pulloutDistance.textContent, '—')
  assert.match(nodes.pulloutRange.textContent, /L3 · Wall → breakout/)
  assert.equal(nodes.pulloutEstimate.textContent, 'Est. 5.53 s · 8.2 m')
  assert.equal(nodes.pulloutOrigin.textContent, 'Includes turn')
  nodes.pulloutJump.onclick()
  assert.deepEqual(selection, [2348, 2514])
  paintBreaststroke(s, m, 2490)
  assert.equal(nodes.pulloutState.textContent, 'Underwater')
  const clip = turnClip()
  paintBreaststroke(clip, compute(clip), 26)
  assert.equal(nodes.pulloutSpeed.textContent, '3.00 yd/s')
  assert.match(nodes.pulloutWindow.textContent, /0.50 s avg · est./)
  assert.equal(nodes.pulloutDistance.textContent, '2.50 yd')
  clip.stroke = 'Butterfly'
  paintBreaststroke(clip, compute(clip), 26)
  assert.equal(nodes.breaststrokeReview.hidden, true)
})
