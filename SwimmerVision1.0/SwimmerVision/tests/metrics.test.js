import { test } from 'node:test'
import assert from 'node:assert/strict'
import { sample } from '../sample.js'
test('race total is available even without an intermediate wall', () => {
  const s = sample()
  s.events = s.events.filter((e) => e.type !== 'Wall')
  const m = compute(s)
  assert.equal(m.total.seconds, 54.8)
  assert.equal(m.wallsComplete, false)
  assert.deepEqual(m.laps, [])
  assert.deepEqual(m.halves, [])
})
test('missing, repeated and extra walls cannot shift lap or half distances', () => {
  for (const course of [25, 50]) {
    const s = fixture()
    s.race = 200
    s.course = course
    const walls = course === 50 ? [32, 69, 107] : [15, 32, 50, 69, 88, 107, 127]
    const race = (marks) => compute({
      ...s,
      frames: Array.from({length: 151}, (_, t) => ({t})),
      events: [
        {type: 'Start', f: 0},
        ...marks.map(f => ({type: 'Wall', f})),
        {type: 'Finish', f: 146},
      ],
    })
    for (const marks of [
      ...walls.map((_, k) => walls.filter((_, i) => i !== k)),
      [walls[1], ...walls.slice(1)],
      [...walls, 130],
      [0, ...walls.slice(1)],
      [...walls.slice(0, -1), 146],
    ]) {
      const m = race(marks)
      assert.equal(m.wallsComplete, false)
      assert.equal(m.total.seconds, 146)
      assert.deepEqual(m.laps, [])
      assert.deepEqual(m.halves, [])
      assert.deepEqual(m.segments, [m.total])
      assert.ok(m.samples.every(v => v.lap === null))
    }
    const complete = race(walls)
    assert.ok(complete.wallsComplete)
    assert.deepEqual(complete.laps.map(l => l.cumulative), [...walls, 146])
    assert.deepEqual(complete.halves.map(h => h.seconds), [69, 77])
  }
})
test('unlabelled practice cycles survive incomplete walls without crossing a turn', () => {
  const s = fixture()
  s.race = 100
  s.events = s.events.filter(e => !['Start', 'Finish'].includes(e.type))
  const m = compute(s)
  assert.equal(m.cycles.length, 1)
  assert.equal(m.cycles[0].lap, null)
  assert.equal(m.cycles[0].cpm, 75)
  s.events.push({type: 'Wall', f: 42})
  assert.equal(compute(s).cycles.length, 0)
})
test('missing intermediate walls do not detach official finish time from its frame', () => {
  const s = fixture()
  s.race = 100
  s.official = [15, 30, 45, 60.01]
  s.frames = Array.from({length: 2062}, (_, i) => ({t: i / 30}))
  s.events = [{type: 'Start', f: 261}, {type: 'Finish', f: 2061}]
  assert.equal(compute(s).total.seconds, 60.01)
})
test('simultaneous strokes, backstroke and underwater exclusion', () => {
  for (let stroke of ['Breaststroke', 'Butterfly', 'Backstroke']) {
    const s = fixture()
    s.stroke = stroke
    if (stroke !== 'Backstroke') {
      s.events = s.events.filter((e) => e.type !== 'Right entry')
      for (const e of s.events)
        if (e.type === 'Left entry') e.type = stroke === 'Butterfly' ? 'Both hands' : 'Extension'
    }
    assert.equal(compute(s).cycles.length, 1)
    s.events.push({ type: 'Kick', f: 35 })
    assert.equal(compute(s).cycles.length, 0)
  }
})
import { compute, frameAt, speeds, comparisons } from '../metrics.js'
const fixture = () => {
  let frames = Array.from({ length: 251 }, (_, i) => ({ t: i * 0.04, d: i * 0.1, seg: 0, score: 0.9 }))
  let events = [
    [0, 'Start'],
    [10, 'Water entry'],
    [12, 'Kick'],
    [20, 'Kick'],
    [25, 'Breakout'],
    [30, 'Left entry'],
    [40, 'Right entry'],
    [50, 'Left entry'],
    [250, 'Finish'],
  ].map(([f, type]) => ({ f, type }))
  return { frames, events, unit: 'm', race: 25, course: 25, stroke: 'Freestyle' }
}
test('demo splits and speed, surface intervals exclude turn', () => {
  let m = compute(sample())
  assert.deepEqual(
    m.laps.map((l) => l.seconds),
    [26.4, 28.4],
  )
  assert.equal(m.cycles.length, 34)
  assert.equal(m.laps[0].breakTime, 4.32)
  assert.equal(m.laps[0].breakDistance, 11.4)
  assert.ok(m.laps.every((l) => l.surface > 1.5))
  assert.equal(m.samples[650].phase, 'Turn')
  assert.equal(m.samples[660].cycle, null)
  assert.equal(m.samples[756].phase, 'Surface')
})
test('landmark crossings and course units', () => {
  let s = fixture(),
    m = compute(s)
  assert.equal(m.laps[0].split15, 6)
  assert.equal(m.laps[0].speed, 2.5)
  assert.equal(m.halves[1].seconds, 5)
  assert.ok(Math.abs(m.laps[0].tempo - 187.5) < 1e-5)
  s.unit = 'yd'
  assert.ok(Math.abs(compute(s).laps[0].split15 - 6.6) < 1e-8)
})
test('opposite entry is required and editing updates both outcomes', () => {
  let s = fixture(),
    m = compute(s)
  assert.equal(m.cycles[0].cpm, 75)
  assert.equal(m.cycles[0].d, 2)
  assert.equal(m.samples[49].cycle, null)
  assert.equal(m.samples[50].cycle.b, 50)
  s.events[7].f = 55
  assert.equal(compute(s).cycles[0].d, 2.5)
  assert.ok(Math.abs(compute(s).cycles[0].cpm - 60) < 1e-8)
  s.events.splice(6, 1)
  assert.equal(compute(s).cycles.length, 0)
})
test('cut and invalid position block unsupported measurements', () => {
  let s = fixture()
  s.events.push({ type: 'Cut', f: 43 })
  let m = compute(s)
  assert.equal(m.cycles.length, 0)
  assert.ok(m.samples[42].b <= 42)
  assert.ok(m.samples[43].a >= 43)
  for (let f of s.frames) delete f.d
  m = compute(s)
  assert.equal(m.max, null)
  assert.equal(m.laps[0].speed, 2.5)
  assert.equal(m.laps[0].breakDistance, null)
  assert.equal(m.laps[0].split15, undefined)
})
test('variable timestamps drive lookup and regression', () => {
  let frames = Array.from({ length: 60 }, (_, i) => {
    let t = i * 0.033 + (i % 3) * 0.002
    return { t, d: t * 1.54, score: 1 }
  })
  let v = speeds(frames)
  frames.forEach((f, i) => {
    assert.equal(frameAt(frames, f.t + 0.00001), i)
    assert.ok(Math.abs(v[i].speed - 1.54) < 1e-8)
  })
  delete frames[30].d
  assert.equal(speeds(frames)[30].speed, undefined)
})
test('speed excludes weak cap matches and repeated video timestamps', () => {
  const frames = Array.from({length:41}, (_, i) =>
    ({t:i/30,d:i/15,origin:'Template match',score:.8}))
  assert.ok(speeds(frames)[20].speed > 1.99)
  frames[25].score = .69
  assert.equal(speeds(frames)[20].speed, undefined)
  assert.equal(speeds(frames)[25].speed, undefined)
  frames[25].score = .7
  assert.ok(speeds(frames)[20].speed > 1.99)
  frames[25].origin = 'Local match'
  frames[25].score = .58
  assert.equal(speeds(frames)[20].speed, undefined)
  frames[25].score = .8
  assert.ok(speeds(frames)[20].speed > 1.99)
  frames[25].t = frames[24].t
  assert.equal(speeds(frames)[20].speed, undefined)
})
test('reference errors are signed and unavailable values stay blank', () => {
  let s = fixture()
  s.checks = [
    { type: 'Official split', at: 1, value: 9.5 },
    { type: 'Breakout', at: 1, value: 24 },
    { type: 'Landmark', at: 200, value: 18 },
  ]
  assert.deepEqual(
    comparisons(s, compute(s)).map((c) => c.error),
    [0.5, 1, 2],
  )
  s.events.shift()
  assert.equal(comparisons(s, compute(s))[0].error, null)
})
