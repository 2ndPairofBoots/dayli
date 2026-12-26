import * as T from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { GLTFExporter } from 'three/addons/exporters/GLTFExporter.js'

const V = T.Vector3,
  up = new V(0, 1, 0)
const edges = [
  [0, 17],
  [17, 1],
  [17, 2],
  [17, 18],
  [18, 7],
  [18, 8],
]
for (let i = 0; i < 2; i++)
  for (let [a, b] of [
    [1, 3],
    [3, 5],
    [5, 13],
    [7, 9],
    [9, 11],
    [11, 15],
  ])
    edges.push([a + i, b + i])
export function coords(f) {
  if (!f?.joints) return
  let p = f.joints.map(([x, y, z]) => new V(x, y, z))
  if (f.headAxis) p.headAxis = new V(...f.headAxis)
  if (f.limbAxes) p.limbAxes = f.limbAxes
  p.push(p[1].clone().lerp(p[2], 0.5), p[7].clone().lerp(p[8], 0.5))
  return p
}
function between(mesh, a, b, side) {
  const diff = b.clone().sub(a)
  const length = diff.length()
  mesh.position.copy(a)
  mesh.scale.y = length
  if (length < 1e-7) {
    mesh.quaternion.identity()
    return
  }
  const y = diff.multiplyScalar(1 / length)
  if (side) {
    const x = y.clone().cross(side)
    // A tracked hand may point along the shoulder line. Avoid singular bases.
    if (x.lengthSq() < 1e-8) x.crossVectors(y, Math.abs(y.y) < 0.9 ? up : new V(1, 0, 0))
    x.normalize()
    mesh.quaternion.setFromRotationMatrix(new T.Matrix4().makeBasis(x, y, x.clone().cross(y)))
  } else mesh.quaternion.setFromUnitVectors(up, y)
}

// Cross sections use a fraction of the landmark interval and two radii in metres.
// Varying the centre of each ellipse shapes the jaw, palm, instep and heel.
function loft(profile, sections = 24, shape = null) {
  const points = [],
    faces = []
  let previous = null
  const ring = ([y, depth, width = depth, offset = 0, lateral = 0]) => {
    const n = depth === 0 ? 1 : sections
    const current = []
    for (let i = 0; i < n; i++) {
      const theta = (2 * Math.PI * i) / n
      const x = depth * Math.sin(theta) + offset
      const z = width * Math.cos(theta) + lateral
      current.push(points.length / 3)
      points.push(x, shape ? shape(x, y, z) : y, z)
    }
    if (previous) {
      for (let i = 0; i < sections; i++) {
        const j = (i + 1) % sections
        const a = previous[i % previous.length],
          b = previous[j % previous.length]
        const c = current[i % n],
          d = current[j % n]
        if (a !== b) faces.push(a, b, c)
        if (c !== d) faces.push(b, d, c)
      }
    }
    previous = current
  }
  // Subdivide each span with a monotone cubic to keep cuffs and joints smooth.
  const rows = profile.map(([t, x, z = x, dx = 0, dz = 0]) => [t, x, z, dx, dz])
  const slopes = rows.map((r, i) =>
    r.map((v, j) => {
      if (!i || i === rows.length - 1) return 0
      const u = rows[i - 1],
        w = rows[i + 1]
      const a = (v - u[j]) / (r[0] - u[0]),
        b = (w[j] - v) / (w[0] - r[0])
      return a * b > 0 ? (2 * a * b) / (a + b) : 0
    }),
  )
  for (let i = 0; i < rows.length; i++) {
    const a = rows[i],
      b = rows[i + 1]
    ring(a)
    if (!b || a[1] === 0 || b[1] === 0) continue
    const dt = b[0] - a[0]
    for (const t of [1 / 3, 2 / 3]) {
      ring(
        a.map((x, k) =>
          k === 0
            ? x + dt * t
            : x +
              (b[k] - x) * t * t * (3 - 2 * t) +
              dt * t * (1 - t) * ((1 - t) * slopes[i][k] - t * slopes[i + 1][k]),
        ),
      )
    }
  }
  const g = new T.BufferGeometry()
  g.setAttribute('position', new T.Float32BufferAttribute(points, 3))
  g.setIndex(faces)
  g.computeVertexNormals()
  return g
}

export function rig() {
  const group = new T.Group(),
    updates = []
  const material = (name, color, roughness, metalness = 0) =>
    new T.MeshStandardMaterial({ name, color, roughness, metalness })
  const shell = material('Porcelain', 0xe1e7e9, 0.46, 0.05)
  const suit = material('Midnight_race_suit', 0x142949, 0.51, 0.06)
  const edge = material('Ocean_binding', 0x39f0d5, 0.31, 0.12)
  const panel = material('Cobalt_panel', 0x1557b4, 0.41, 0.1)
  const cap = material('Citrus_silicone', 0xff5724, 0.32, 0.03)
  const seal = material('Goggle_seal', 0x081526, 0.38)
  const lens = material('Mirrored_lens', 0x2be2ff, 0.16, 0.46)
  lens.emissive.setHex(0x023947)
  const add = (part, name, geometry, mat) => {
    const mesh = new T.Mesh(geometry, mat)
    mesh.name = name
    part.add(mesh)
    return mesh
  }
  const shellSphere = new T.SphereGeometry(1, 20, 14)
  function oval(part, name, mat, position, radii) {
    const m = add(part, name, shellSphere, mat)
    m.position.set(...position)
    m.scale.set(...radii)
    return m
  }
  // Attach details in the segment's local frame. The same transforms drive GLB.
  function segment(name, a, b, profile, mat = shell, axis = 'shoulder') {
    const root = new T.Group()
    root.name = name
    group.add(root)
    if (profile) add(root, name + '_surface', loft(profile), mat)
    updates.push((p, shoulder, hip) => {
      // A downward pull crosses the antipode of `up`. Anchor even the
      // round segments to the body frame to avoid a sudden half-turn.
      const side = axis === 'hip' ? hip : axis === 'shoulder' ? shoulder :
        p.limbAxes ? (a < 7 ? shoulder : hip) : null
      // Optional procedural twist references travel with the pose, including
      // in GLB keyframes. Tracked frames retain the original body axes.
      const twist = a === 5 || a === 6 ? p.limbAxes?.hand?.[a - 5]
        : a === 11 || a === 12 ? p.limbAxes?.foot?.[a - 11] : null
      between(root, p[a], p[b], twist ? new V(...twist) :
        name === 'Head' && p.headAxis ? p.headAxis : side)
    })
    return root
  }
  segment('Chest', 18, 17, [
    [-0.1, 0],
    [0, 0.086, 0.135],
    [0.17, 0.088, 0.134],
    [0.32, 0.087, 0.126],
    [0.45, 0.094, 0.14],
    [0.63, 0.108, 0.165],
    [0.76, 0.118, 0.183, 0.004],
    [0.87, 0.116, 0.196, 0.003],
    [0.96, 0.102, 0.208],
    [1.02, 0.088, 0.188],
    [1.08, 0.07, 0.135],
    [1.13, 0.049, 0.082],
    [1.17, 0],
  ])
  const waist = segment(
    'Waist',
    18,
    17,
    [
      [-0.31, 0],
      [-0.23, 0.076, 0.115, -0.016],
      [-0.14, 0.105, 0.157, -0.009],
      [-0.025, 0.114, 0.178, -0.008],
      [0.07, 0.106, 0.166, -0.005],
      [0.17, 0.098, 0.146],
      [0.246, 0.097, 0.141],
      [0.25, 0],
    ],
    suit,
    'hip',
  )
  add(
    waist,
    'Belt',
    loft([
      [0.202, 0.098, 0.145],
      [0.224, 0.099, 0.145],
      [0.238, 0.098, 0.144],
    ]),
    edge,
  )
  segment('Neck', 17, 0, [
    [0, 0.074, 0.073],
    [0.28, 0.066, 0.059],
    [0.58, 0.059, 0.055],
    [0.81, 0.059, 0.054],
    [0.88, 0],
  ])
  const head = segment('Head', 17, 0, [
    [0.44, 0, 0, 0.025],
    [0.5, 0.051, 0.04, 0.036],
    [0.57, 0.07, 0.055, 0.026],
    [0.74, 0.09, 0.074, 0.014],
    [0.94, 0.097, 0.081, 0.003],
    [1.11, 0.095, 0.08],
    [1.28, 0.076, 0.064],
    [1.45, 0],
  ])
  // The tilted cap hem clears the goggles at the brow and tucks around the nape.
  add(
    head,
    'Swim_cap',
    loft(
      [
        [0.8, 0.101, 0.085],
        [0.88, 0.106, 0.089],
        [1.04, 0.107, 0.09],
        [1.23, 0.098, 0.084],
        [1.37, 0.074, 0.066],
        [1.455, 0.043, 0.039],
        [1.49, 0],
      ],
      32,
      (x, y) => y + 3.25 * x * Math.max(0, (1.49 - y) / 0.69),
    ),
    cap,
  )
  add(
    head,
    'Goggles',
    loft(
      [
        [0.9, 0.108, 0.091],
        [0.915, 0.11, 0.092],
        [0.96, 0.11, 0.092],
        [0.976, 0.108, 0.091],
      ],
      32,
      (x, y) => y + 0.54 * x,
    ),
    seal,
  )
  oval(head, 'Nose', shell, [0.094, 0.856, 0], [0.023, 0.081, 0.014])
  oval(head, 'Bridge', seal, [0.109, 0.982, 0], [0.007, 0.025, 0.025])
  for (let i = 0; i < 2; i++) {
    const sign = i ? 1 : -1
    const prefix = i ? 'Right_' : 'Left_'
    oval(
      head,
      prefix + 'eye_cup',
      seal,
      [0.093, 0.983, sign * 0.037],
      [0.026, 0.107, 0.038],
    ).rotation.y = -sign * 0.39
    oval(
      head,
      prefix + 'lens',
      lens,
      [0.111, 0.99, sign * 0.046],
      [0.014, 0.079, 0.031],
    ).rotation.y = -sign * 0.39
    // A paired diagonal flash identifies the cap from either side.
    for (let n = 0; n < 2; n++) {
      const flash = oval(
        head,
        prefix + 'flash_' + n,
        shell,
        [0.008, n ? 1.25 : 1.16, sign * (n ? 0.082 : 0.086)],
        [0.047, 0.022, 0.004],
      )
      flash.rotation.z = -0.2
      flash.rotation.x = -sign * 0.13
    }
    // Round the overlapping ends around the same pivot on both segments.
    // At full flexion the outside of the elbow/knee remains covered by the
    // proximal segment, without separate hinge balls or extra export tracks.
    segment(
      prefix + 'arm',
      1 + i,
      3 + i,
      [
        [-0.215, 0],
        [-0.18, 0.039],
        [-0.1, 0.061],
        [0.025, 0.072],
        [0.16, 0.071],
        [0.31, 0.06],
        [0.47, 0.058],
        [0.59, 0.056],
        [0.77, 0.046],
        [0.88, 0.043],
        [1, 0.043],
        [1.06, 0.039],
        [1.104, 0.028],
        [1.128, 0.015],
        [1.136, 0],
      ],
      shell,
      null,
    )
    segment(
      prefix + 'forearm',
      3 + i,
      5 + i,
      [
        [-0.157, 0],
        [-0.13, 0.023],
        [-0.084, 0.036],
        [0, 0.043],
        [0.17, 0.051],
        [0.26, 0.049],
        [0.48, 0.042],
        [0.68, 0.033],
        [0.89, 0.027],
        [1, 0.027],
        [1.062, 0.022],
        [1.09, 0.013],
        [1.102, 0],
      ],
      shell,
      null,
    )
    const hand = segment(prefix + 'hand', 5 + i, 13 + i, [
      [-0.13, 0],
      [0, 0.024, 0.029],
      [0.23, 0.024, 0.04],
      [0.45, 0.02, 0.044],
      [0.56, 0.017, 0.041],
      [0.63, 0.009, 0.028],
      [0.66, 0],
    ])
    // Fingers are fixed to the palm. Pose tracking supplies only one hand point.
    for (const [j, length] of [0.52, 0.57, 0.535, 0.436].entries()) {
      const digit = oval(
        hand,
        prefix + 'finger_' + j,
        shell,
        [-0.005, 0.48 + length * 0.5, sign * (j - 1.5) * 0.019],
        [0.011, length * 0.5, 0.0108],
      )
      digit.rotation.x = sign * (j - 1.5) * 0.015
    }
    const thumb = oval(
      hand,
      prefix + 'thumb',
      shell,
      [0.008, 0.37, -sign * 0.036],
      [0.016, 0.265, 0.014],
    )
    thumb.rotation.x = -sign * 0.095
    segment(
      prefix + 'thigh',
      7 + i,
      9 + i,
      [
        [0.66, 0.052],
        [0.75, 0.063],
        [0.84, 0.058],
        [0.94, 0.053],
        [1, 0.052],
        [1.065, 0.044],
        [1.098, 0.029],
        [1.112, 0.015],
        [1.117, 0],
      ],
      shell,
      null,
    )
    const jammer = segment(
      prefix + 'jammer',
      7 + i,
      9 + i,
      [
        [-0.207, 0],
        [-0.17, 0.058, 0.055],
        [-0.08, 0.093, 0.084],
        [0.02, 0.104, 0.09],
        [0.21, 0.106, 0.088],
        [0.39, 0.099, 0.083],
        [0.53, 0.091, 0.078],
        [0.68, 0.077, 0.07],
        [0.768, 0.068, 0.066],
        [0.77, 0],
      ],
      suit,
      'hip',
    )
    add(
      jammer,
      prefix + 'seam',
      loft([
        [0.727, 0.074, 0.069],
        [0.743, 0.073, 0.069],
        [0.755, 0.072, 0.068],
      ]),
      edge,
    )
    // Side panels run along the outside of the suit.
    add(
      jammer,
      prefix + 'panel',
      loft(
        [
          [-0.047, 0, 0, 0.01, sign * 0.08],
          [0.06, 0.04, 0.008, 0.01, sign * 0.088],
          [0.24, 0.053, 0.009, 0.003, sign * 0.085],
          [0.49, 0.037, 0.009, -0.009, sign * 0.077],
          [0.67, 0.019, 0.008, -0.017, sign * 0.066],
          [0.717, 0, 0, -0.02, sign * 0.064],
        ],
        16,
      ),
      panel,
    )
    segment(
      prefix + 'calf',
      9 + i,
      11 + i,
      [
        [-0.12, 0],
        [-0.098, 0.03, 0.028],
        [-0.05, 0.047, 0.044],
        [0, 0.052, 0.048],
        [0.035, 0.052, 0.048],
        [0.122, 0.055, 0.05, 0.004],
        [0.28, 0.063, 0.055, 0.012],
        [0.41, 0.059, 0.052, 0.012],
        [0.54, 0.048, 0.044, 0.009],
        [0.76, 0.033, 0.035, 0.004],
        [0.89, 0.028, 0.03],
        [1, 0.031, 0.033],
        [1.055, 0.022, 0.023],
        [1.076, 0],
      ],
      shell,
      'hip',
    )
    const foot = segment(
      prefix + 'foot',
      11 + i,
      15 + i,
      [
        [-0.22, 0, 0, 0.02],
        [-0.135, 0.029, 0.03, 0.019],
        [0.03, 0.042, 0.035, 0.002],
        [0.23, 0.041, 0.039, -0.008],
        [0.48, 0.033, 0.043, -0.011],
        [0.68, 0.028, 0.047, -0.01],
        [0.8, 0.024, 0.047, -0.009],
        [0.925, 0.018, 0.038, -0.008, -sign * 0.005],
        [1.05, 0, 0, -0.007, -sign * 0.015],
      ],
      shell,
      'hip',
    )
    oval(foot, prefix + 'toe', shell, [-0.008, 0.927, -sign * 0.026], [0.017, 0.119, 0.015])
  }
  function update(p) {
    group.scale.setScalar(p ? 1 : 0)
    if (!p) return
    const shoulder = p[2].clone().sub(p[1]),
      hip = p[8].clone().sub(p[7])
    for (const fn of updates) fn(p, shoulder, hip)
  }
  return { group, update }
}
export async function glb(frames, simulated = false) {
  if (!frames.some((f) => f.joints)) throw Error('No supported poses to export.')
  const { group, update } = rig(),
    scene = new T.Scene()
  group.name = simulated ? 'Illustrative_swimmer' : 'Swimmer'
  if (simulated) group.userData = {
    source: 'SwimmerVision procedural animation',
    measured: false,
    scope: 'Illustrative motion with a configured finish. No athlete measurements or performance prediction.',
  }
  scene.add(group)
  const channels = []
  for (let part of [group, ...group.children])
    for (let attr of part === group ? ['scale'] : ['position', 'scale', 'quaternion']) {
      channels.push({ part, attr, values: [] })
    }
  for (let f of frames) {
    update(coords(f))
    for (let { part, attr, values } of channels) values.push(...part[attr].toArray())
  }
  let times = frames.map((f) => f.t)
  let tracks = channels.map(({ part, attr, values }) => {
    let K = attr === 'quaternion' ? T.QuaternionKeyframeTrack : T.VectorKeyframeTrack
    return new K(
      part.name + '.' + attr,
      times,
      values,
      simulated ? T.InterpolateLinear : T.InterpolateDiscrete,
    )
  })
  return new GLTFExporter().parseAsync(scene, {
    binary: true,
    animations: [new T.AnimationClip(simulated ? 'Simulated_race' : 'Source_frames', -1, tracks)],
  })
}

export function viewport(canvas) {
  const renderer = new T.WebGLRenderer({ canvas, antialias: true, alpha: true })
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2))
  const scene = new T.Scene(),
    camera = new T.PerspectiveCamera(35, 2, 0.01, 24)
  const orbit = new OrbitControls(camera, canvas)
  orbit.enablePan = false
  orbit.minDistance = 1
  orbit.maxDistance = 6
  let body = rig(),
    skeleton = new T.Group(),
    trail = new T.Group()
  const dots = Array.from({ length: 19 }, () => {
    let m = new T.Mesh(
      new T.SphereGeometry(0.021, 12, 10),
      new T.MeshBasicMaterial({ color: 0x5dffe0, depthTest: false }),
    )
    m.renderOrder = 4
    skeleton.add(m)
    return m
  })
  const bones = edges.map(() => {
    let m = new T.Mesh(
      new T.CylinderGeometry(0.005, 0.005, 1, 8).translate(0, 0.5, 0),
      new T.MeshBasicMaterial({
        color: 0x16dfcc,
        depthTest: false,
        transparent: true,
        opacity: 0.82,
      }),
    )
    m.renderOrder = 3
    skeleton.add(m)
    return m
  })
  const lines = [0, 1].map((i) => {
    let line = new T.Line(
      new T.BufferGeometry(),
      new T.LineBasicMaterial({ color: i ? 0x57eed1 : 0x80aaff, transparent: true, opacity: 0.69 }),
    )
    trail.add(line)
    return line
  })
  let grid = new T.GridHelper(16, 54, 0x457889, 0x39556e)
  grid.position.y = -0.51
  grid.material.transparent = true
  grid.material.opacity = 0.46
  let key = new T.DirectionalLight(0xffffff, 2.6)
  key.position.set(1, 4, 1)
  let rim = new T.DirectionalLight(0x77eaff, 3.1)
  rim.position.set(-1, 1, -3)
  scene.add(
    grid,
    body.group,
    skeleton,
    trail,
    key,
    rim,
    new T.HemisphereLight(0xd9edff, 0x7a92c3, 1.75),
  )
  scene.fog = new T.FogExp2(0x101929, 0.2)
  function draw() {
    renderer.render(scene, camera)
  }
  orbit.addEventListener('change', draw)
  new ResizeObserver(() => {
    let w = canvas.clientWidth,
      h = canvas.clientHeight
    if (!w || !h) return
    camera.aspect = w / h
    camera.updateProjectionMatrix()
    renderer.setSize(w, h, false)
    draw()
  }).observe(canvas)
  function preset(name) {
    camera.position.set(
      ...{
        Above: [0, 2.55, 0.001],
        Below: [0, -1.85, 1.68],
        Side: [0, 0.01, 2.5],
        Orbit: [0.78, 1.29, 2.18],
      }[name],
    )
    orbit.target.set(0.015, 0.01, 0)
    orbit.update()
    draw()
  }
  preset('Orbit')
  return {
    preset,
    update(F, i, opt) {
      let f = F[i],
        p = coords(f)
      body.update(p)
      body.group.visible = opt.avatar
      skeleton.visible = !!p && (opt.skeleton || opt.confidence)
      trail.visible = !!p && opt.trail
      if (p) {
        dots.forEach((dot, k) => {
          dot.position.copy(p[k])
          let q = f.joints[k]?.[3] ?? 1
          dot.material.color.set(
            opt.confidence ? (q < 0.5 ? 0xff6c62 : q < 0.8 ? 0xffbf58 : 0x49f2b6) : 0x73ffe4,
          )
        })
        bones.forEach((m, k) => between(m, p[edges[k][0]], p[edges[k][1]]))
        if (opt.trail)
          lines.forEach((line, j) => {
            let pts = []
            for (let k = i; k >= 0 && F[k].seg === f.seg && f.t - F[k].t < 0.69 && F[k].joints; k--)
              pts.push(coords(F[k])[5 + j])
            line.geometry.dispose()
            line.geometry = new T.BufferGeometry().setFromPoints(pts)
          })
      }
      draw()
    },
  }
}
