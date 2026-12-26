import { reviewTiming, filmReference, distanceAt } from '../pace-line.js'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { laneFromSides, laneLine, laneAt, validLane, shotBounds } from '../lane-map.js'

const lane = {
  a: 0,
  b: 50,
  points: [
    [0.1, 0.1],
    [0.9, 0.1],
    [0.9, 0.9],
    [0.1, 0.9],
  ],
}
test('A marker spans both ropes, changes direction on return and respects partial views', () => {
  const first = laneLine(lane, 50, 10, 500)
  assert.equal(first.x, 260)
  assert.equal(first.half, 200)
  assert.deepEqual(first, laneLine(lane, 50, 90, 500))
  assert.deepEqual(first, laneLine(lane, 50, 110, 500))
  assert.equal(laneLine({ ...lane, a: 15 }, 50, 10, 500), undefined)
  assert.equal(laneLine({ ...lane, b: 30 }, 50, 65, 500), undefined)
  assert.equal(laneLine({ ...lane, b: 25 }, 25, 37.5, 900).x, 500)
})
test('Lines reverse at either wall with either starting end in short and long course pools', () => {
  for (const course of [25, 50]) {
    for (const mirror of [false, true]) {
      const points = lane.points.map(([x, y]) => [mirror ? 1 - x : x, y])
      const x = (d) => laneLine({ ...lane, points, b: course }, course, d, 500).x
      for (const turn of [1, 2, 3]) {
        const d = turn * course
        const right = (turn % 2 === 1) !== mirror
        assert.equal(x(d - 1), x(d + 1))
        assert.equal(Math.sign(x(d) - x(d - 1)), right ? 1 : -1)
        assert.equal(Math.sign(x(d + 1) - x(d)), right ? -1 : 1)
      }
    }
  }
})
test('Known oblique camera mapping agrees with both exact projected endpoints', () => {
  const project = (x, y) => [
    (0.22 + 0.48 * x + 0.1 * y) / (1 + 0.6 * x + 0.08 * y),
    (0.1 + 0.3 * x + 0.42 * y) / (1 + 0.6 * x + 0.08 * y),
  ]
  for (const mirror of [true, false]) {
    const camera = (x, y) => {
      const [u, v] = project(x, y)
      return [mirror ? 1 - u : u, v]
    }
    const map = { a: 5, b: 45, points: [camera(0, 0), camera(1, 0), camera(1, 1), camera(0, 1)] }
    for (const height of [562.5, 900, 1500])
      for (const d of [5, 15, 25, 35, 45]) {
        const { x, y, angle, half } = laneLine(map, 50, d, height)
        for (const k of [0, 1]) {
          const h = half * (k ? 1 : -1)
          const [u, v] = camera((d - 5) / 40, k)
          assert.ok(Math.abs(x - h * Math.sin((angle * Math.PI) / 180) - u * 1000) < 1e-8)
          assert.ok(Math.abs(y + h * Math.cos((angle * Math.PI) / 180) - v * height) < 1e-8)
        }
      }
  }
})
test('Reject crossed, collapsed, out of bounds and incompatible lane shapes', () => {
  const [a, b, c, d] = lane.points
  for (const points of [
    [a, b, d, c],
    [a, a, c, d],
    [a, b, c],
    [a, b, c, [-1, 1]],
    [a, b, c, [NaN, 0]],
  ])
    assert.equal(validLane({ ...lane, points }, 50), false)
  assert.equal(validLane(lane, 25), false)
  const partial = { ...lane, points: [[-0.04, 0.1], [0.9, 0.1], [0.9, 0.9], [-0.03, 0.9]] }
  assert.equal(validLane(partial, 50), false)
  assert.equal(validLane(partial, 50, true), true)
  assert.ok(laneLine(partial, 50, 25, 500, true))
})

test('Tracked camera maps can interpolate after a marked corner leaves the picture', () => {
  const first = { ...lane, f: 0, start: 0, end: 4, group: 'pan', seed: 0 }
  const last = { ...first, f: 2, points: [[-0.05, 0.1], [0.86, 0.1], [0.86, 0.9], [-0.04, 0.9]] }
  const s = { course: 50, events: [], frames: [0, 0.1, 0.2, 0.3].map((t) => ({ t })), laneMaps: [first, last] }
  const mid = laneAt(s, 1)
  assert.ok(mid?.estimated)
  assert.ok(mid.points[0][0] < first.points[0][0])
  assert.ok(laneAt(s, 2).points[0][0] < 0)
  assert.ok(laneLine(laneAt(s, 2), 50, 25, 500, true))
})
test('Camera pans interpolate by timestamp only between matched points within one shot', () => {
  const s = { events: [{ type: 'Cut', f: 4 }], frames: [0, 0.1, 0.17, 0.4, 0.5].map((t) => ({ t })) }
  const first = { ...lane, f: 0, start: 0, end: 4 }
  const last = { ...first, f: 3, points: first.points.map(([x, y]) => [x + 0.08, y]) }
  s.laneMaps = [first, last]
  assert.deepEqual(shotBounds(s, 3), [0, 4])
  assert.ok(Math.abs(laneAt(s, 1).points[0][0] - 0.12) < 1e-10)
  assert.equal(laneAt(s, 4), undefined)
  s.events.push({ type: 'Cut', f: 2 })
  assert.equal(laneAt(s, 1), undefined)
  s.laneMaps = [{ ...first, fixed: true }]
  assert.ok(laneAt(s, 1))
  assert.equal(laneAt(s, 2), undefined)
})

test('Pan keyframes survive a broken clock but cannot interpolate across it', () => {
  for (const badTime of [0.1, 0.05, NaN, Infinity]) {
    const s = {
      events: [],
      frames: [0, 0.1, badTime, 0.2, 0.27, 0.31].map((t) => ({ t })),
      laneMaps: [0, 3, 5].map((f) => ({ ...lane, f, start: 0, end: 6 })),
    }
    assert.equal(laneAt(s, 0), s.laneMaps[0])
    assert.equal(laneAt(s, 1), undefined)
    assert.equal(laneAt(s, 2), undefined)
    assert.equal(laneAt(s, 3), s.laneMaps[1])
    assert.ok(laneAt(s, 4).estimated)
  }
})

test('A saved swim carries timed crossings into a differently filmed lane without importing camera coordinates', () => {
  const original = {
    course: 50,
    unit: 'm',
    race: 50,
    lane: 2,
    frames: Array.from({ length: 38 }, (_, t) => ({ t })),
    events: [
      { f: 10, type: '15 m mark' },
      { f: 17, type: '25 m mark' },
    ],
  }
  const reference = reviewTiming(original, {
    start: 2,
    finish: 37,
    laps: [{ lap: 1, a: 2, b: 37, cumulative: 35 }],
  })
  const target = { course: 50, unit: 'm', race: 50, lane: 7 }
  const times = filmReference(reference, target)
  assert.deepEqual(times, [
    [15, 8],
    [25, 15],
    [50, 35],
  ])
  assert.equal(laneLine(lane, 50, distanceAt(times, 15), 500).x, 500)
  assert.deepEqual(filmReference(reference, { ...target, course: 25 }), [])
  assert.deepEqual(filmReference(reference, { ...target, race: 100 }), [])
})

test('Two clicks per side preserve existing projections and allow either side first', () => {
  const [a, b, c, d] = lane.points
  const map = (points) => laneFromSides({ ...lane, points }, 50)
  assert.deepEqual(map([a, b, d, c]), lane)
  assert.deepEqual(map([a, b, c, d]), lane)
  assert.deepEqual(map([d, c, a, b]).points, [d, c, b, a])
  assert.equal(map([a, b, d]), undefined)
  assert.equal(map([a, b, a, b]), undefined)
  for (const distance of [0, 10, 35, 50, 70, 95]) {
    assert.deepEqual(laneLine(map([a, b, d, c]), 50, distance, 500), laneLine(lane, 50, distance, 500))
  }
})
