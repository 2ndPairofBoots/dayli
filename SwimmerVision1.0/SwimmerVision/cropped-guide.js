import { automaticMatch, weakMatch } from './metrics.js'
import { validLane } from './lane-map.js'

// laneGuide contains visible rope segments, not calibrated cross-sections.
// Intersect their local screen normal through the cap with both segments.
function ropeSpan(points, x, y, height) {
  if (!validLane({ points, a: 0, b: 1 }, 1)) return
  const [a, b, c, d] = points.map(([u, v]) => [1000 * u, height * v])
  const left = Math.max(a[0], d[0]), right = Math.min(b[0], c[0])
  if (right - left < 200 || x <= left || x >= right) return
  const top = (b[1] - a[1]) / (b[0] - a[0])
  const bottom = (c[1] - d[1]) / (c[0] - d[0])
  const above = a[1] + top * (x - a[0]) - y
  const below = d[1] + bottom * (x - d[0]) - y
  const gap = below - above
  // Match the local support and cap clearance checks in swimmer_lane.
  if (gap < .038 * height || gap > .45 * height || Math.min(-above, below) < .15 * gap) return
  const slope = (top + bottom) / 2
  const start = above / (1 + slope * top), end = below / (1 + slope * bottom)
  const supported = t => left <= x - slope * t && x - slope * t <= right
  if (!(start < 0 && end > 0 && supported(start) && supported(end))) return
  const mid = (start + end) / 2
  return {
    kind: 'lane', x: x - slope * mid, y: y + mid,
    angle: Math.atan(slope) * 180 / Math.PI,
    half: (end - start) * Math.hypot(1, slope) / 2,
  }
}

// Display only this frame's observation. No focus crop, identity-stop
// candidate, previous position or race distance can supply a missing cap.
export function capGuide(s, i, height) {
  const f = s.frames[i]
  if (!f || !Number.isFinite(height) || height <= 0 || f.medium === 'Underwater' ||
      !Array.isArray(f.head) || f.head.length !== 2 || !f.head.every(Number.isFinite) ||
      f.ambiguous || f.identityStops?.some(stop => stop.frame === i)) return null
  if (automaticMatch(f.origin)) {
    if (weakMatch(f) || f.score > 1) return null
    // A new cut can invalidate a previously tracked segment in either direction.
    if (Number.isInteger(f.seg) && s.events?.some(e => e.type === 'Cut' &&
        Math.min(i, f.seg) < e.f && e.f <= Math.max(i, f.seg))) return null
  } else if (f.origin !== 'Manual' && f.origin !== 'Reviewed cap') return null
  const x = f.head[0] * 1000, y = f.head[1] * height
  if (!(0 <= x && x <= 1000 && 0 <= y && y <= height)) return null
  const half = Number.isFinite(f.radius) ? Math.min(42, Math.max(24, f.radius * 1500)) : 24
  return ropeSpan(f.laneGuide, x, y, height) ?? { kind: 'cap', x, y, angle: 0, half }
}
