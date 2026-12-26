import test from 'node:test'
import assert from 'node:assert/strict'
import { Vector3 } from 'three'
import { angle } from '../joint-review.js'
import { coords, rig } from '../rig.js'
import { cyclesFor } from '../strokes.js'
import { breastPhases as phase, pose, raceAt } from '../technique.js'

const cfg = { stroke: 'Breaststroke', course: 25, distance: 50, seconds: 30, tempo: 1, breakout: 8 }
const { surfaceStart, cadence } = raceAt(cfg, 0)
const cycle = p => raceAt(cfg, surfaceStart + p * 60 / cadence)
const distance = (a, b) => Math.hypot(...a.slice(0, 3).map((v, i) => v - b[i]))

test('Breaststroke cues follow the actual hand, cap and ankle paths', () => {
  const frames = Array.from({ length: 501 }, (_, i) => cycle(i / 500))
  const peak = fn => frames.reduce((a, b) => fn(a) > fn(b) ? a : b)
  const wide = peak(f => f.joints[14][2])
  const breath = peak(f => f.depth + f.joints[0][1])
  const kick = peak(f => f.joints[12][2])
  assert.equal(wide.detail, 'Catch')
  assert.ok(wide.joints[4][1] > wide.joints[6][1])
  assert.equal(breath.detail, 'Insweep')
  assert.ok(breath.joints[14][2] < breath.joints[6][2])
  assert.ok(breath.joints[6][2] < breath.joints[4][2])
  assert.equal(cycle(.46).detail, 'Reach forward')
  assert.equal(kick.detail, 'Whip kick')
  assert.ok(Math.abs(breath.phase - phase.breath) < .005)
  assert.ok(Math.abs(kick.phase - phase.spread) < .01)
  // The review marks approximate spread, not a 3D ankle measurement.
  const delays = cyclesFor().filter(c => c.kick != null).map(c => c.phase / 100)
  const delay = kick.phase - breath.phase
  assert.ok(delay >= Math.min(...delays) && delay <= Math.max(...delays))
  assert.equal(cycle(.85).detail, 'Glide')
})

test('Breaststroke flexes the ankles before pressing back and closing into glide', () => {
  const pull = cycle(.25).joints, fold = cycle(phase.kick).joints
  const spread = cycle(phase.spread).joints, glide = cycle(.85).joints
  assert.ok(angle(pull, [8, 10, 12]) > 175)
  assert.ok(angle(fold, [8, 10, 12]) < 75)
  assert.ok(angle(fold, [10, 12, 16]) < 115)
  assert.ok(fold[16][2] > fold[12][2] && fold[12][2] > fold[10][2])
  assert.ok(spread[12][0] < fold[12][0] && spread[12][2] > fold[12][2])
  assert.ok(angle(spread, [2, 4, 6]) > 170)
  assert.ok(angle(glide, [10, 12, 16]) > 155)
  assert.ok(glide[12][2] < glide[8][2])
  assert.deepEqual(pose(cfg.stroke, .9, 0, 0), pose(cfg.stroke, 0, 0, 0))
})

test('Mirrored limbs keep their lengths, head scale and anatomical side through the cycle', () => {
  for (let n = 0; n <= 300; n++) {
    const { joints: j, depth } = cycle(n / 300)
    const centre = j[1].map((x, k) => (x + j[2][k]) / 2)
    assert.ok(Math.abs(distance(centre, j[0]) - Math.hypot(.22, .025)) < 1e-8)
    for (let k = 1; k < 17; k += 2) {
      assert.ok(j[k][2] < 0)
      assert.ok(distance(j[k + 1], [j[k][0], j[k][1], -j[k][2]]) < 1e-8)
    }
    for (const [a, b, length] of [
      [1, 3, .318], [3, 5, .266], [5, 13, .153],
      [7, 9, .447], [9, 11, .423], [11, 15, .183],
    ]) assert.ok(Math.abs(distance(j[a], j[b]) - length) < 1e-8)
    assert.ok(angle(j, [1, 3, 5]) > 60)
    assert.ok(angle(j, [3, 5, 13]) > 140)
    assert.ok(j[15][1] + depth < 0 && j[11][1] + depth < 0)
  }
})

test('Mesh palms turn inward, soles face back and neither side crosses the centreline', () => {
  const body = rig()
  const normal = name => new Vector3(1, 0, 0).applyQuaternion(body.group.getObjectByName(name).quaternion)
  body.update(coords(cycle(.14)))
  assert.ok(normal('Right_hand').z > .2)
  body.update(coords(cycle(.36)))
  assert.ok(normal('Right_hand').z < -.2)
  body.update(coords(cycle(.6)))
  assert.ok(normal('Right_foot').x < -.6)
  const v = new Vector3()
  for (let n = 0; n <= 100; n++) {
    body.update(coords(cycle(n / 100)))
    body.group.updateMatrixWorld(true)
    for (const name of ['Right_hand', 'Right_foot']) {
      body.group.getObjectByName(name).traverse(mesh => {
        if (!mesh.isMesh) return
        const points = mesh.geometry.attributes.position
        for (let i = 0; i < points.count; i++) {
          v.fromBufferAttribute(points, i).applyMatrix4(mesh.matrixWorld)
          if (v.z < 0) assert.fail(`${mesh.name} crosses the midline at ${n}%`)
        }
      })
    }
  }
})

test('Segment orientations stay continuous through both pullouts, including the downward pull', () => {
  const body = rig()
  const previous = body.group.children.map(part => part.quaternion.clone())
  for (let n = 0; n <= cfg.seconds * 50; n++) {
    const frame = raceAt(cfg, n / 50)
    body.update(coords(frame))
    body.group.children.forEach((part, i) => {
      if (n && previous[i].angleTo(part.quaternion) > .5) assert.fail(`${part.name} flipped at ${frame.t}`)
      previous[i].copy(part.quaternion)
    })
  }
})
