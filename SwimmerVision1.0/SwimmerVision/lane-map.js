// Corners go around the lane: A on rope 1, B on rope 1, B on rope 2, A on rope 2.
// The two diagonals meet at the physical center of the rectangle. Their intersection
// fractions give the homogeneous weights for the four projected corners.
const sub = (a, b) => [a[0] - b[0], a[1] - b[1]]
const cross = (a, b) => a[0] * b[1] - a[1] * b[0]
const mix = (a, b, t) => a.map((v, k) => v + (b[k] - v) * t)
function weights(points, overscan = false) {
  const margin = overscan ? 0.12 : 0
  if (
    !Array.isArray(points) || points.length !== 4 ||
    points.some((p) => !Array.isArray(p) || p.length !== 2 || p.some((v) => !Number.isFinite(v) || v < -margin || v > 1 + margin))
  )
    return
  const [a, b, c, d] = points
  const ac = sub(c, a),
    bd = sub(d, b),
    ab = sub(b, a)
  const det = cross(ac, bd)
  if (Math.abs(det) < 0.0002) return
  const t = cross(ab, bd) / det,
    u = cross(ab, ac) / det
  const w = [1 - t, 1 - u, t, u]
  if (Math.min(...w) < 0.01) return
  return w
}

export function validLane(lane, course, overscan = false) {
  return (
    Number.isFinite(lane.a) &&
    Number.isFinite(lane.b) &&
    lane.a >= 0 &&
    lane.b > lane.a &&
    lane.b <= course &&
    !!weights(lane.points, overscan)
  )
}

// The editor collects two parallel sides in the same direction. Keep the saved
// perimeter order so old maps and newly added pan frames use the same geometry.
export function laneFromSides(draft, course) {
  if (draft.points.length !== 4) return
  const [a, b, c, d] = draft.points
  const lane = { ...draft, points: [a, b, d, c] }
  if (validLane(lane, course)) return lane
  // Also accept tracing the opposite side back toward the starting end.
  if (validLane(draft, course)) return draft
}

// Both ends share a world-space thickness. Project it onto the screen normal
// at each edge, keeping a small display minimum for wide shots.
export function surfaceLine(a, b, scaleA, scaleB) {
  const [dx, dy] = sub(b, a)
  const length = Math.hypot(dx, dy)
  if (length < 1) return
  const width = (pxPerM) => Math.min(11, Math.hypot(3.5, pxPerM * 0.1))
  return {
    x: (a[0] + b[0]) / 2,
    y: (a[1] + b[1]) / 2,
    angle: (Math.atan2(-dx, dy) * 180) / Math.PI,
    half: length / 2,
    widths: [width(scaleA), width(scaleB)],
  }
}

// Each comparison turns on its own clock. Only the on-water position reverses.
export function poolPosition(distance, course) {
  if (!Number.isFinite(distance) || distance < 0 || !Number.isFinite(course) || course <= 0) return
  return course - Math.abs((distance % (2 * course)) - course)
}

export function laneLine(lane, course, distance, height, overscan = false) {
  const position = poolPosition(distance, course)
  if (position == null || !validLane(lane, course, overscan) || !(height > 0)) return
  if (position < lane.a || position > lane.b) return
  const fraction = (position - lane.a) / (lane.b - lane.a)
  const w = weights(lane.points, overscan)
  function edge(i, j) {
    const t = (fraction * w[j]) / ((1 - fraction) * w[i] + fraction * w[j])
    const [x, y] = mix(lane.points[i], lane.points[j], t)
    return [x * 1000, y * height]
  }
  const a = edge(0, 1),
    b = edge(3, 2)
  if (
    Math.max(a[0], b[0]) < 0 ||
    Math.min(a[0], b[0]) > 1000 ||
    Math.max(a[1], b[1]) < 0 ||
    Math.min(a[1], b[1]) > height
  )
    return
  const across = sub(b, a)
  function scale(i, j) {
    const [x, y] = sub(lane.points[j], lane.points[i])
    const derivative = (w[i] * w[j]) / ((1 - fraction) * w[i] + fraction * w[j]) ** 2
    return (
      (Math.abs(cross([x * 1000, y * height], across)) * derivative) /
      (Math.hypot(...across) * (lane.b - lane.a))
    )
  }
  return surfaceLine(a, b, scale(0, 1), scale(3, 2))
}

export function shotBounds(s, frame) {
  let start = 0,
    end = s.frames.length
  for (const e of s.events)
    if (e.type === 'Cut') {
      if (e.f <= frame) start = Math.max(start, e.f)
      else end = Math.min(end, e.f)
    }
  return [start, end]
}

export function laneAt(s, frame) {
  if (!s.laneMaps?.length) return
  const [start, end] = shotBounds(s, frame)
  const maps = s.laneMaps.filter(
    (m) =>
      m.f >= start &&
      m.f < end &&
      (!m.group || (m.seed >= start && m.seed < end)) &&
      frame >= m.start &&
      frame < m.end,
  )
  if (!maps.length) return
  const fixed = maps.find((m) => m.fixed || m.f === frame)
  if (fixed) return fixed
  const a = maps.findLast((m) => m.f < frame),
    b = maps.find((m) => m.f > frame)
  if (!a || !b || a.a !== b.a || a.b !== b.b) return
  if (a.group !== b.group || (a.group && s.frames[b.f].t - s.frames[a.f].t > 0.25)) return
  // A timestamp reversal can still yield a plausible fraction on both sides.
  // Keep the measured keys but require an unbroken clock for the pan between them.
  for (let k = a.f + 1; k <= b.f; k++) {
    if (!(s.frames[k]?.t > s.frames[k - 1]?.t)) return
  }
  const t = (s.frames[frame].t - s.frames[a.f].t) / (s.frames[b.f].t - s.frames[a.f].t)
  if (!(t > 0 && t < 1)) return
  const points = a.points.map((p, k) => mix(p, b.points[k], t))
  if (weights(points, true)) return { ...a, points, gap: a.gap >= 0 ? a.gap : b.gap, estimated: true }
}
