import test from 'node:test'
import assert from 'node:assert/strict'
import { finalistSplit, jointAgreement } from '../breaststroke-reference.js'
import { frameWall } from '../frame-wall.js'
import { wallMap } from '../pool-auto.js'
import checks from '../joint-checks.json' with { type: 'json' }
import poses from '../inspection.json' with { type: 'json' }

test('same-length references use adjacent timed walls, never a finish average', () => {
  const final = {checks:[[50,32.24],[100,67.48],[150,103.1]], seconds:139.32}
  assert.equal(finalistSplit(final, 2).toFixed(2), '35.24')
  assert.equal(finalistSplit(final, 4).toFixed(2), '36.22')
  final.checks.pop()
  assert.equal(finalistSplit(final, 4), undefined)
  assert.equal(finalistSplit(final, 0), undefined)
})

test('keep withheld predictions in the denominator; exclude side and rejected examples', () => {
  const overhead = Object.fromEntries(Object.entries(checks).filter(([k]) => poses[k]))
  assert.deepEqual(jointAgreement(overhead), { total:24, visible:17, matched:14 })
  assert.deepEqual(jointAgreement(overhead,true), { total:24, visible:24, matched:24 })
  const missing = structuredClone(overhead)
  delete missing[2496].readings[0].consensus
  assert.deepEqual(jointAgreement(missing,true), { total:24, visible:23, matched:23 })
})

test('paused frame needs common ends and one-sided water before proposing a scale', () => {
  const width = 400, height = 240
  const data = new Uint8ClampedArray(width*height*4)
  const image = {data,width,height}
  for (let y=0;y<height;y++) for (let x=0;x<width;x++)
    data.set(x < 40 ? [85,85,85,255] : [15,100,195,255],4*(y*width+x))
  for (const y of [30,90,150,210]) {
    assert.equal(frameWall(image), undefined)
    for (let x=40;x<112;x++) data.set([192,30,30,255],4*(y*width+x))
  }
  const observation = frameWall(image)
  assert.equal(observation.wall, 'left')
  assert.equal(wallMap(observation,50,'right').a,45)
  assert.equal(wallMap(observation,50,''), undefined)
  for (let y=0;y<height;y++) for (let x=0;x<40;x++)
    data.set([15,100,195,255],4*(y*width+x))
  assert.equal(frameWall(image), undefined)
})
