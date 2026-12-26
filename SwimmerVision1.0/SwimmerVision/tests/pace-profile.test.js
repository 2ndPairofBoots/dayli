import { test } from 'node:test'
import assert from 'node:assert/strict'
import { compute } from '../metrics.js'
import { nationals } from '../nationals.js'
import { sample } from '../sample.js'
import { filmReference, reviewTiming, raceClock, distanceAt, paceAt } from '../pace-line.js'
import { poolPosition } from '../lane-map.js'

function breaststroke() {
  // Two lengths with different glide and propulsion speeds. Vary the camera
  // intervals so a calculation based on frame count cannot give the right fit.
  const frames = Array.from({ length: 401 }, (_, i) => {
    const t = i / 10 + (i % 2 ? 0.01 : 0)
    const d = t <= 10 ? 1.5 * t : t <= 20 ? 15 + (t - 10) : 25 + 1.25 * (t - 20)
    return { t: t + 8, d, seg: 1, origin: 'Template match', score: 0.9 }
  })
  return {
    course: 25, unit: 'm', race: 50, stroke: 'Breaststroke', frames,
    events: [{ f: 0, type: 'Start' }, { f: 100, type: '15 m mark' },
      { f: 200, type: 'Wall' }, { f: 400, type: 'Finish' }],
  }
}

test('local fits follow timestamped position, preserving the mark and reversing only the pool direction', () => {
  const s = breaststroke()
  s.frames[100].d = 14.9
  s.frames[200].d = 24.6
  const timing = reviewTiming(s, compute(s))
  const reference = filmReference(JSON.parse(JSON.stringify(timing)), { ...s, lane: 8 })
  const early = paceAt(reference, 5.05)
  assert.equal(early.source, 'cap')
  assert.ok(Math.abs(early.distance - 7.575) < 1e-9)
  assert.ok(Math.abs(early.speed - 1.5) < 1e-9)
  assert.ok(Math.abs(paceAt(reference, 14).speed - 1) < 1e-9)
  assert.ok(Math.abs(paceAt(reference, 25).speed - 1.25) < 1e-9)
  for (const [d, t] of Object.entries(timing.marks)) {
    assert.equal(paceAt(reference, t).distance, Number(d))
    assert.equal(distanceAt(reference, t), Number(d))
  }
  const pos = t => poolPosition(paceAt(reference, t).distance, 25)
  assert.ok(pos(19) < pos(20) && pos(20) > pos(21))
  assert.deepEqual(paceAt(reference, 44), { time: 40, distance: 50, speed: null, source: 'finished' })
})

test('weak, missing, backward, implausible and invalid samples cannot supply local speeds', () => {
  for (const invalid of [
    { score: 0.699 }, { score: undefined, origin: 'Local match' }, { d: NaN }, { d: null },
    { d: 7 }, { d: 12 }, { d: 12, seg: 2 }, { d: 26 }, { t: 12.91 }, { t: NaN },
  ]) {
    const s = breaststroke()
    Object.assign(s.frames[50], invalid)
    const points = filmReference(reviewTiming(s, compute(s)), s)
    assert.equal(paceAt(points, 5).source, 'gap', JSON.stringify(invalid))
    assert.equal(paceAt(points, 5.5).source, 'cap')
  }
})

test('camera changes, calibration changes and time gaps break a local fit even at matched distances', () => {
  for (const change of [
    s => s.events.push({ type: 'Cut', f: 51 }),
    s => { s.frames[51].seg = 2 },
    s => { for (let i = 51; i <= 53; i++) delete s.frames[i].d },
    s => { s.frames.splice(51, 3); for (const e of s.events) if (e.f > 51) e.f -= 3 },
  ]) {
    const s = breaststroke()
    change(s)
    const points = filmReference(reviewTiming(s, compute(s)), s)
    assert.equal(paceAt(points, 5.05).source, 'gap')
    assert.equal(paceAt(points, 6).source, 'cap')
  }
})

test('Huggins uses only the local rope scale and visible cap; gaps, walls and saved replay stay honest', () => {
  const s = nationals(), m = compute(s)
  const before = structuredClone(s.frames)
  const timing = reviewTiming(s, m)
  const saved = JSON.parse(JSON.stringify(timing))
  assert.doesNotMatch(JSON.stringify(saved), /head|wall|focus|pixelsPerM|lane|score/)
  const points = filmReference(saved, s)
  const at = i => paceAt(points, raceClock(s, m, i))
  assert.deepEqual(s.frames, before)
  assert.equal(at(2182).distance, s.frames[2182].d)
  assert.equal(at(2155).source, 'rope')
  assert.equal(at(2165).source, 'gap')
  assert.equal(at(2247).distance, 95)
  assert.equal(at(2348).distance, 100)
  assert.equal(at(2665).distance, 115)
  assert.ok(at(2155).speed > 0 && at(2600).speed > at(2155).speed + 0.1)
  assert.equal(at(4551).speed, null)
  assert.equal(at(4047).source, 'split')
  for (const [i, [d, t]] of points.entries()) {
    if (!i) continue
    assert.ok(d >= points[i - 1][0] && t > points[i - 1][1])
  }
  assert.deepEqual(filmReference(saved, { ...s, course: 25 }), [])
  saved.tracks[0].points[0][1] = -1
  assert.equal(paceAt(filmReference(saved, s), raceClock(s, m, 2155)).source, 'split')
})

test('split and finish averages never claim tracking or simulation, and demo fits stay labelled', () => {
  assert.deepEqual(paceAt([[50, 30], [100, 70]], 50),
    { time: 50, distance: 75, speed: 1.25, source: 'split' })
  assert.deepEqual(paceAt([[100, 70]], 35),
    { time: 35, distance: 50, speed: 100 / 70, source: 'finish' })
  assert.equal(paceAt([], 1), null)
  assert.equal(paceAt([[50, 25]], -1), null)
  assert.equal(paceAt([[50, 0]], 1), null)
  const s = sample()
  const points = filmReference(reviewTiming(s, compute(s)), s)
  assert.equal(paceAt(points, 7).source, 'demo')
  assert.notEqual(paceAt(points, 7).speed, paceAt(points, 8).speed)
})
