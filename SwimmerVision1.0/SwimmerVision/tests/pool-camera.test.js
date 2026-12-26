import test from 'node:test'
import assert from 'node:assert/strict'
import { cameraLine, poolCamera } from '../pool-cameras.js'
import { broadcastLine, sideCamera, relativeSideLine } from '../broadcast-surface.js'
import { nationals } from '../nationals.js'
import { laneAt } from '../lane-map.js'
import { cameraPixels, followCorners } from '../camera-track.js'

const s = { nationals: true, events: [] }

test('Surface estimates are scoped to the verified clip, cuts and visible regions', () => {
  let mapped = 0,
    side = 0
  for (let i = 261; i <= 4654; i++) {
    if (poolCamera(s, i)) mapped++
    if (sideCamera(s, i)) side++
  }
  assert.equal(mapped, 1306)
  assert.equal(side, 479)
  assert.equal(poolCamera({ ...s, nationals: false }, 2128), undefined)
  assert.equal(poolCamera(s, 400), undefined)
  assert.equal(poolCamera({ ...s, events: [{ type: 'Cut', f: 1240 }] }, 1250), undefined)
  const turn = poolCamera(s, 1250)
  assert.equal(turn.estimated, true)
  assert.deepEqual(cameraLine(turn, 49, 562.5), cameraLine(turn, 51, 562.5))
  assert.equal(cameraLine(turn, 44.9, 562.5), undefined)
  for (const [i, d, x, y] of [
    [717, 25, 273, 132],
    [1779, 75, 259, 148],
    [2925, 125, 294, 174],
    [4047, 175, 328, 212],
  ]) {
    const line = broadcastLine(s, i, {}, d, 562.5)
    assert.ok(error(line, x, y) < 6)
    assert.equal(broadcastLine(s, i, {}, d + 3, 562.5), undefined)
    const later = broadcastLine(s, i, {}, d + 1, 562.5)
    assert.equal(later.x > line.x, d % 100 === 25)
  }
})

function error(line, x, y) {
  const r = (line.angle * Math.PI) / 180
  return Math.abs((x - line.x * 0.64) * Math.cos(r) + (y - line.y * 0.64) * Math.sin(r))
}

test('cropped side pans use the observed cap between two marker views, not a fixed screen coordinate', () => {
  const race = nationals()
  const at = (k, distance, gap = 0) => relativeSideLine(race, k, distance, distance+gap, 562.5)
  for (const [i,d,sign] of [[600,20,1],[1900,80,-1],[3900,170,-1]]) {
    assert.equal(sideCamera(race,i), undefined)
    const [x,y] = race.frames[i].head
    assert.ok(error(at(i,d),640*x,360*y)<1e-6)
    assert.ok(sign*(at(i,d,1).x-at(i,d).x)>0)
    assert.equal(at(i,d,3),undefined)
  }
  assert.equal(at(1900,99,2),undefined)
  race.events.push({f:1910,type:'Cut'})
  assert.equal(at(1900,80),undefined)
  race.events.pop()
  race.frames[1900].score = .55
  assert.equal(at(1900,80),undefined)
  delete race.frames[1900].head
  assert.equal(at(1900,80),undefined)
})

// Interior rope transitions and a midpoint float, manually read in the
// 640 x 360 review. This measures overlay alignment, not race accuracy.
test('Projected distances agree with intermediate ropes on all five surfaces', (t) => {
  const points = [
    [261, 5, 373, 207],
    [261, 5, 350, 142],
    [291, 5, 356, 196],
    [291, 5, 334, 131],
    [1200, 45, 315, 165],
    [1200, 45, 294, 206],
    [1260, 45, 308, 164],
    [1260, 45, 293, 205],
    [1360, 45, 343, 166],
    [1380, 45, 375, 165],
    [2096, 5, 235, 265],
    [2128, 5, 253, 267],
    [2128, 5, 262, 101],
    [2293, 5, 285, 273],
    [2293, 5, 288, 105],
    [2665, 5, 247, 278],
    [2665, 5, 256, 109],
    [2777, 5, 198, 278],
    [2777, 5, 214, 108],
    [2755, 25, 588, 276],
    [3440, 45, 375, 161],
    [3440, 45, 354, 202],
    [3540, 45, 315, 154],
    [3540, 45, 299, 196],
    [3680, 45, 395, 159],
    [3680, 45, 375, 202],
    [4551, 5, 277, 175],
    [4551, 5, 236, 66],
    [4587, 5, 343, 172],
    [4587, 5, 303, 62],
    [4654, 5, 382, 170],
    [4654, 5, 344, 62],
  ]
  const errors = points
    .map(([i, d, x, y]) => error(cameraLine(poolCamera(s, i), d, 562.5), x, y))
    .sort((a, b) => a - b)
  const median = (errors[15] + errors[16]) / 2
  t.diagnostic(
    '640 x 360 px, median ' +
      median.toFixed(2) +
      ', p95 ' +
      errors[30].toFixed(2) +
      ', max ' +
      errors.at(-1).toFixed(2),
  )
  assert.ok(median < 2)
  assert.ok(errors[30] < 5)
  assert.ok(errors.at(-1) < 6)
})

test('Automatic maps never bridge tracking loss, a new cut or a timestamp gap', () => {
  const points = [
    [0.1, 0.1],
    [0.9, 0.12],
    [0.8, 0.9],
    [0.2, 0.9],
  ]
  const data = {
    frames: Array.from({ length: 11 }, (_, i) => ({ t: i / 30 })),
    events: [],
    laneMaps: [0, 2, 4, 6].map((f) => ({
      a: 0,
      b: 25,
      start: 0,
      end: 11,
      points,
      f,
      seed: f < 4 ? 0 : 4,
      group: f < 4 ? 'left' : 'right',
    })),
  }
  assert.ok(laneAt(data, 1).estimated)
  assert.equal(laneAt(data, 3), undefined)
  data.frames[6].t = 0.5
  assert.equal(laneAt(data, 5), undefined)
  data.events.push({ type: 'Cut', f: 2 })
  assert.equal(laneAt(data, 2), undefined)
  assert.ok(laneAt(data, 4))
})

test('Bidirectional camera match recovers known motion, rejects texture loss and ambiguous repeats', () => {
  const width = 180,
    height = 120
  const points = [
    [0.2, 0.25],
    [0.8, 0.25],
    [0.8, 0.75],
    [0.2, 0.75],
  ]
  const make = (dx, dy, kind) => {
    const data = new Uint8ClampedArray(4 * width * height)
    for (let i = 0; i < width * height; i++) {
      const x = (i % width) - dx,
        y = Math.floor(i / width) - dy
      const v =
        kind === 'flat'
          ? 30
          : kind === 'repeat'
            ? x % 8 < 4
              ? 0
              : 255
            : Math.trunc(120 + 115 * Math.sin(x * 3.8 + y * 1.3 + x * y * 0.69))
      data.set([v, v, v, 255], 4 * i)
    }
    return cameraPixels({ data, width, height })
  }
  const prev = make(0, 0)
  const result = followCorners(prev, make(7, -4), points)
  assert.ok(result.match > 0.99)
  for (const [i, [x, y]] of result.points.entries()) {
    assert.ok(Math.abs((x - points[i][0]) * width - 7) < 1e-6)
    assert.ok(Math.abs((y - points[i][1]) * height + 4) < 1e-6)
  }
  for (const kind of ['flat', 'repeat'])
    assert.equal(followCorners(make(0, 0, kind), make(2, 0, kind), points), undefined)
  const blocked = make(7, -4)
  for (let y = 0; y < 52; y++) blocked.pixels.fill(0, width * y, width * y + 70)
  assert.equal(followCorners(prev, blocked, points), undefined)
  const bridge = followCorners(prev, blocked, points, prev, points, {})
  assert.equal(bridge.gap, 0)
  assert.deepEqual(bridge.points, result.points)
  const locked = followCorners(blocked, make(10, -3), bridge.points, prev, points, { gap: 0 })
  assert.equal(locked.gap, -1)
  assert.equal(followCorners(prev, blocked, points, prev, points, { expired: true }), undefined)
  for (let y = 0; y < 52; y++) blocked.pixels.fill(0, width * y, width * y + width)
  assert.equal(followCorners(prev, blocked, points, prev, points, {}), undefined)
})
