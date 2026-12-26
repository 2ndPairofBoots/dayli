// Validate the actual 50 m breaststroke download produced by technique_ui.py.
import { readFileSync } from 'node:fs'
import assert from 'node:assert/strict'
import validator from 'gltf-validator'
import { Quaternion } from 'three'
import { raceAt, planWalls } from '../technique.js'
import { coords, rig } from '../rig.js'

const bytes = readFileSync('.analysis/simulation.glb')
const { issues } = await validator.validateBytes(bytes)
assert.equal(issues.numErrors, 0, JSON.stringify(issues.messages.slice(0, 2)))
const end = 20 + bytes.readUInt32LE(12)
const doc = JSON.parse(bytes.toString('utf8', 20, end))
const clip = doc.animations[0]
assert.equal(clip.name, 'Simulated_race')
const cfg = { stroke:'Breaststroke', distance:50, course:25, seconds:38, plan:'build', tempo:1, breakout:8 }
cfg.walls = planWalls(cfg).map(t => Math.round(t * 100) / 100)
const body = rig()
const tracks = ['Left_hand','Right_hand','Left_foot','Right_foot'].map(name => {
  const channel = clip.channels.find(({target}) =>
    target.path === 'rotation' && doc.nodes[target.node].name === name)
  const sampler = clip.samplers[channel.sampler]
  assert.equal(sampler.interpolation, 'LINEAR')
  const acc = doc.accessors[sampler.output]
  assert.equal(acc.count, 951)
  const view = doc.bufferViews[acc.bufferView]
  const offset = end + 8 + (view.byteOffset || 0) + (acc.byteOffset || 0)
  return {name, offset, stride:view.byteStride || 16, part:body.group.getObjectByName(name)}
})
for (let i = 0; i <= 950; i++) {
  body.update(coords(raceAt(cfg, i / 25)))
  for (const {name, offset, stride, part} of tracks) {
    const q = new Quaternion(...[0,1,2,3].map(k => bytes.readFloatLE(offset + stride*i + 4*k)))
    assert.ok(q.normalize().angleTo(part.quaternion) < 1e-5, `${name} differs from preview at sample ${i}`)
  }
}
console.log(`3,804 limb rotations match preview; ${issues.numWarnings} GLB warnings`)
