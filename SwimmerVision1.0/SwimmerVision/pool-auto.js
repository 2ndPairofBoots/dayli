import { validLane } from './lane-map.js'

// A red rope end alone cannot tell which end of the race it represents.
// The six reviewed edits have known broadcast orientations. Other recordings
// can use evidence local to a shot or an explicit orientation override.
export function startSide(s) {
  if (s.startSide !== undefined) return s.startSide
  if (s.nationals) return 'left'
  if (s.cameraTest) return s.cameraTest === 'erf9ideKeAA' ? 'right' : 'left'
  return ''
}

export function wallMap(observation, course, side) {
  if (!['left', 'right'].includes(side) || !['left', 'right'].includes(observation?.wall) ||
      !Array.isArray(observation.points) || observation.points.length !== 4) return
  const near = observation.wall === side
  const [a, b, c, d] = observation.points
  const lane = {
    points: near ? [a, b, c, d] : [b, a, d, c],
    a: near ? 0 : course - 5,
    b: near ? 5 : course,
    ropes: observation.ropes,
    residual: observation.residual,
    name: 'Detected wall',
    automatic: true,
  }
  if (validLane(lane, course) || (observation.flow && validLane(lane, course, true))) return lane
}

// The observed wall and the 5 m transition define transverse lines. Intersect
// each with the two ropes around the cap. Never turn lane width into metres.
export function selectedLaneMap(map, frame, course) {
  const g = frame.laneGuide
  if (!map || !g || !frame.head || frame.medium === 'Underwater' ||
      ((frame.origin === 'Template match' || frame.origin === 'Local match') &&
        !(Number.isFinite(frame.score) && frame.score >= 0.7)) ||
      !validLane({ points: g, a: 0, b: 5 }, course)) return
  const [x, y] = frame.head
  function atX(a, b) {
    if (!(a[0] < x && x < b[0])) return NaN
    return a[1] + (x - a[0]) * (b[1] - a[1]) / (b[0] - a[0])
  }
  if (!(atX(g[0], g[1]) < y && y < atX(g[3], g[2]))) return
  function cross(a, b, c, d) {
    const dx = b[0] - a[0], dy = b[1] - a[1]
    const u = d[0] - c[0], v = d[1] - c[1]
    const det = dx * v - dy * u
    const t = ((c[0] - a[0]) * v - (c[1] - a[1]) * u) / det
    const k = ((c[0] - a[0]) * dy - (c[1] - a[1]) * dx) / det
    // Allow small endpoint differences from contour thickness, never extend
    // a wall scale to a lane outside the supporting group of ropes.
    if (!(t >= -0.04 && t <= 1.04 && k >= -0.04 && k <= 1.04)) return
    return [a[0] + t * dx, a[1] + t * dy]
  }
  const [a, b, c, d] = map.points
  const points = [cross(a,d,g[0],g[1]), cross(b,c,g[0],g[1]),
    cross(b,c,g[3],g[2]), cross(a,d,g[3],g[2])]
  const narrowed = { ...map, points, selected: true, name: 'Detected wall · selected lane' }
  if (validLane(narrowed, course)) return narrowed
}

function shotIds(s, cuts) {
  let shot = 0
  return s.frames.map(({ t }, i) => {
    const dt = t - s.frames[i - 1]?.t
    if (cuts.has(i) || !(dt > 0 && dt <= 0.25)) shot++
    return shot
  })
}

function eventSides(s, rows, shots) {
  const sides = new Map()
  const lengths = s.race / s.course
  if (!Number.isInteger(lengths) || lengths < 1 || s.unit !== 'm') return sides
  for (const event of s.events) {
    if (event.type !== 'Start' && event.type !== 'Finish') continue
    const end = event.type === 'Finish' && lengths % 2 === 1
    for (const row of rows) {
      if (Math.abs(row.f - event.f) > 5 || shots[row.f] !== shots[event.f]) continue
      const frame = s.frames[row.f]
      if (!(Math.abs(frame.t - s.frames[event.f].t) <= 0.2) ||
          !selectedLaneMap(wallMap(row, s.course, 'left'), frame, s.course)) continue
      const [x, y] = frame.head
      function edge(p, q) {
        return p[0] + (q[0] - p[0]) * (y - p[1]) / (q[1] - p[1])
      }
      const [a, b, c, d] = row.points
      const ratio = (x - edge(a,d)) / (edge(b,c) - edge(a,d))
      if (!(ratio >= 0 && ratio <= 0.35)) continue
      const votes = sides.get(shots[row.f]) ?? new Set()
      votes.add(end ? (row.wall === 'left' ? 'right' : 'left') : row.wall)
      sides.set(shots[row.f], votes)
    }
  }
  return new Map([...sides].filter(([, votes]) => votes.size === 1)
    .map(([shot, votes]) => [shot, [...votes][0]]))
}

// Interpolate only a short run of independently detected ends. Never connect
// observations across a cut, a missing observation or a reversal.
export function buildWallMaps(s) {
  const result = new Map(),
    side = startSide(s)
  if ((!side && s.startSide !== undefined) || (s.unit && s.unit !== 'm')) return result
  const cuts = new Set(s.events.filter((e) => e.type === 'Cut').map((e) => e.f))
  const shots = shotIds(s, cuts)
  // Matching the geometry of two wall observations is insufficient when a
  // swimmer has been reselected in between. Keep identity runs separate.
  const changed = (i) => {
    const a = s.frames[i-1], b = s.frames[i]
    return a && a.seg !== b.seg && (Number.isInteger(a.seg) || Number.isInteger(b.seg))
  }
  const observations = new Map((s.poolViews ?? []).map(row => [row.f, row]))
  const flow = []
  s.frames.forEach((frame, f) => {
    const row = frame.laneWall
    if (!row) return
    if (row.flow) flow.push({ ...row, f })
    else observations.set(f, { ...row, f })
  })
  const rows = [...observations.values()].filter(r =>
    Number.isInteger(r.f) && s.frames[r.f] && r.ropes >= 4 && r.residual >= 0 &&
    r.residual <= 6 && wallMap(r, s.course, 'left')).sort((a,b) => a.f - b.f)
  if (rows.length < 3) return result
  const close = (a, b) => {
    if (!a || !b || a.wall !== b.wall || b.f - a.f > 5 || a.f >= b.f || !s.frames[b.f]) return false
    const dt = s.frames[b.f].t - s.frames[a.f].t
    if (!(dt > 0 && dt <= 0.25)) return false
    for (let k = a.f + 1; k <= b.f; k++) {
      if (cuts.has(k) || changed(k) || !(s.frames[k]?.t > s.frames[k - 1]?.t)) return false
    }
    // Compare across the shared vertical span even if spray hides an outside rope.
    const span = (o) => [Math.max(o.points[0][1], o.points[1][1]), Math.min(o.points[2][1], o.points[3][1])]
    const aa = span(a),
      bb = span(b)
    const y0 = Math.max(aa[0], bb[0]),
      y1 = Math.min(aa[1], bb[1])
    if (y1 - y0 < 0.13) return false
    for (const y of [y0, y1])
      for (const j of [0, 1]) {
        const x = (o) => {
          const p = o.points[j],
            q = o.points[3 - j]
          return p[0] + ((y - p[1]) * (q[0] - p[0])) / (q[1] - p[1])
        }
        if (Math.abs(x(a) - x(b)) > 0.068) return false
      }
    return true
  }
  const valid = rows.map((r, i) => close(rows[i - 1], r))
  const verified = (i) => valid[i] && (valid[i - 1] || valid[i + 1])
  const inferred = side ? null : eventSides(s,
    rows.filter((r, i) => verified(i) || verified(i + 1)), shots)
  for (let i = 1; i < rows.length; i++) {
    if (!verified(i)) continue
    const a = rows[i - 1],
      b = rows[i],
      from = s.frames[a.f].t,
      dt = s.frames[b.f].t - from
    const orientation = side || inferred.get(shots[a.f])
    if (!orientation) continue
    for (let k = a.f; k <= b.f; k++) {
      const t = (s.frames[k].t - from) / dt
      const points = a.points.map((p, j) => p.map((v, c) => v + t * (b.points[j][c] - v)))
      const map = wallMap(
        { ...a, points, ropes: Math.min(a.ropes, b.ropes), residual: Math.max(a.residual, b.residual) },
        s.course,
        orientation,
      )
      if (map) result.set(k, { ...map, inferredSide: !side, estimated: k !== a.f && k !== b.f })
    }
  }
  // Optical flow can extend a confirmed run, never establish a scale by itself.
  for (const row of flow) {
    const seed = result.get(row.seed)
    if (!seed || seed.estimated || result.has(row.f) || shots[row.seed] !== shots[row.f] ||
        s.frames[row.f].seg !== s.frames[row.seed].seg ||
        s.frames.slice(Math.min(row.seed,row.f)+1, Math.max(row.seed,row.f)+1)
          .some((_,i) => changed(Math.min(row.seed,row.f)+1+i)) ||
        Math.abs(s.frames[row.f].t - s.frames[row.seed].t) > 0.25 ||
        !row.flow.anchored || !(row.flow.residual <= 1.5)) continue
    const map = wallMap(row, s.course, side || inferred.get(shots[row.f]))
    if (map && map.a === seed.a) result.set(row.f, { ...map, ...row.flow, inferredSide: !side,
      estimated: true, trackedWall: true })
  }
  // Once a swimmer is selected, loss of either rope suppresses that automatic
  // overlay. Preserve the separate, explicitly reviewed and manual maps.
  const tracked = new Set((s.anchors ?? []).filter(a => a.autoLane && !a.points?.length).map(a => a.f))
  for (const [k, map] of result) {
    const frame = s.frames[k]
    if (!(frame.laneGuide || tracked.has(frame.seg) || frame.medium === 'Underwater' ||
        (tracked.size && !frame.head))) continue
    const lane = selectedLaneMap(map, frame, s.course)
    if (lane) result.set(k, lane)
    else result.delete(k)
  }
  return result
}

export async function cameraRequest(s, f, signal, config = {}) {
  const response = await fetch('/api/pool-camera', {
    method: 'POST',
    signal,
    headers: { 'Content-Type': 'application/json', 'X-SwimmerVision': 'local' },
    body: JSON.stringify({ key: s.key, f, ...config }),
  })
  if (!response.ok) {
    if (response.status === 404) throw Error('Clip missing from this server session. Reopen the footage.')
    if (response.status === 400) throw Error('This frame is outside the indexed clip.')
    throw Error('The local detector could not read this frame.')
  }
  return response.json()
}

export async function multiTrack(s, seed, signal) {
  const { f, points } = seed
  let first = f,
    end = f + 1
  const step = (k) => s.frames[k].t - s.frames[k - 1].t
  while (
    first > seed.start &&
    f - first < 180 &&
    s.frames[f].t - s.frames[first - 1].t <= 6 &&
    step(first) > 0 &&
    step(first) <= 0.25
  )
    first--
  while (
    end < seed.end &&
    end - f <= 180 &&
    s.frames[end].t - s.frames[f].t <= 6 &&
    step(end) > 0 &&
    step(end) <= 0.25
  )
    end++
  const { maps, stops } = await cameraRequest(s, f, signal, { first, end, points })
  const group = crypto.randomUUID()
  const tracked = [...maps, { f, points }]
    .map((m) => ({ ...seed, ...m, seed: f, group, fixed: false }))
    .sort((a, b) => a.f - b.f)
  if (!tracked.every((m) => validLane(m, s.course, true))) throw Error('Unstable camera geometry')
  return { tracked, stops }
}
