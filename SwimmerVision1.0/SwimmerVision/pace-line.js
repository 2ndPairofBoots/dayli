import { poolPosition } from './lane-map.js'
import { weakMatch } from './metrics.js'
import { collectTracks, withTracks } from './pace-profile.js'
export { paceAt } from './pace-profile.js'

// Keep race timing and gaps cumulative across turns.
// Keep measured checkpoint times when a local race is later used in a different pool.
export function reviewTiming(s, m, projections) {
  if (
    s.unit !== 'm' ||
    ![25, 50].includes(s.course) ||
    !Number.isInteger(m.start) ||
    !Number.isInteger(m.finish) ||
    m.finish <= m.start
  )
    return
  const marks = { 0: 0, [s.race]: raceClock(s, m, m.finish) }
  const complete = m.laps.length === s.race / s.course &&
    m.laps.every((l, i) => l.lap === i + 1 && l.a === (i ? m.laps[i - 1].b : m.start) && l.b > l.a) &&
    m.laps.at(-1)?.b === m.finish
  if (complete) {
    for (const lap of m.laps) {
      const base = (lap.lap - 1) * s.course
      marks[base + s.course] = raceClock(s, m, lap.b)
      for (const event of s.events) {
        if (event.f <= lap.a || event.f >= lap.b || !/^(5|15|25|35|45) m mark$/.test(event.type)) continue
        const d = parseInt(event.type)
        if (d < s.course) marks[base + d] = raceClock(s, m, event.f)
      }
    }
  }
  const timing = { marks, course: s.course, finish: s.race }
  const points = filmReference(timing, s)
  if (!(marks[s.race] >= s.race / 3 && points.length)) return
  if (complete) {
    const tracks = collectTracks(s, m, points, projections ?? prepareProjection(s))
    if (tracks.length) timing.tracks = tracks
  }
  return timing
}

export function filmReference(timing, race) {
  if (race.unit !== 'm' || timing?.course !== race.course || timing?.finish !== race.race) return []
  const points = Object.entries(timing.marks || {})
    .map(([d, t]) => [+d, t])
    .sort((a, b) => a[0] - b[0])
  if (
    points[0]?.[0] !== 0 ||
    points.at(-1)?.[0] !== race.race ||
    points[0][1] < 0 ||
    points.some(
      ([d, t], i) =>
        !Number.isFinite(d) ||
        !Number.isFinite(t) ||
        (i && (d <= points[i - 1][0] || t <= points[i - 1][1])),
    )
  )
    return []
  return withTracks(points.slice(1).map(([d, t]) => [d, t - points[0][1]]), timing.tracks)
}

export function distanceAt(marks, t) {
  if (!Number.isFinite(t) || t < 0 || !marks?.length) return null
  let d0 = 0,
    t0 = 0
  for (const [d, end, sample] of marks) {
    if (!Number.isFinite(d) || !Number.isFinite(end) || d < d0 || (d === d0 && !sample) || end <= t0) return null
    if (t <= end) return d0 + (d - d0) * ((t - t0) / (end - t0))
    d0 = d
    t0 = end
  }
  return d0
}

export function raceClock(s, m, i) {
  if (!Number.isInteger(m.start) || i < m.start || (Number.isInteger(m.finish) && i > m.finish)) return null
  const elapsed = s.frames[i]?.t - s.frames[m.start]?.t
  if (!Number.isFinite(elapsed) || elapsed < 0) return null
  // Snap reviewed contacts to the timing sheet even when video frames round the clock.
  if (i === m.finish && Number.isFinite(m.total?.seconds)) return m.total.seconds
  const wall = m.laps?.find((l) => l.b === i)
  return Number.isFinite(wall?.cumulative) ? wall.cumulative : elapsed
}

// Only the reviewed Nationals recording has these 640x360 camera measurements.
// Keep derived geometry out of frames: it must never count as measured telemetry.
export function prepareProjection(s) {
  const estimates = new Map()
  if (!s.nationals) return estimates
  const breaks = new Set(
    s.events
      .filter((e) => ['Cut', 'Start', 'Wall', 'Turn begins', 'Push-off', 'Finish'].includes(e.type))
      .map((e) => e.f),
  )
  let prev
  for (const [i, f] of s.frames.entries()) {
    if (breaks.has(i) || (i && !(f.t > s.frames[i - 1].t))) prev = undefined
    if (!f.pool) continue
    const start = prev
    prev = i
    if (start === undefined || i - start > 60) continue
    const a = s.frames[start].pool,
      b = f.pool
    const span = f.t - s.frames[start].t
    // The longest consecutive same-side pair is 56 frames at 30 fps.
    if (
      !(span > 0 && span <= 2) ||
      a.base !== b.base ||
      a.direction !== b.direction ||
      !(a.pixelsPerM > 0 && b.pixelsPerM > 0)
    )
      continue
    for (let k = start + 1; k < i; k++) {
      const ratio = (s.frames[k].t - s.frames[start].t) / span
      estimates.set(k, {
        base: a.base,
        direction: a.direction,
        wall: a.wall + ratio * (b.wall - a.wall),
        pixelsPerM: a.pixelsPerM + ratio * (b.pixelsPerM - a.pixelsPerM),
        interpolated: true,
      })
    }
  }
  return estimates
}

export function projectedLine(s, f, distance, height) {
  const position = poolPosition(distance, s.course)
  if (position == null || distance > s.race || !(height > 0)) return null
  let x, y, dx, dy
  if (f.pool) {
    const { base, wall, direction, pixelsPerM } = f.pool
    if (!(pixelsPerM > 0) || Math.abs(direction) !== 1) return null
    // Both reviewed wall scales measure rightward from the starting end.
    const delta = Math.abs(position - poolPosition(base, s.course))
    if (delta > (base === 100 ? 25 : 5)) return null
    x = ((wall + delta * pixelsPerM) * 1000) / 640
    y = ((base === 100 ? 249 : 200) * height) / 360
    dx = 1
    dy = 0
  } else {
    const anchor = s.anchors?.find((a) => a.f === f.seg)
    if (
      !anchor ||
      !(anchor.b > anchor.a) ||
      f.points?.length !== 2 ||
      Math.floor(anchor.a / s.course) !== Math.ceil(anchor.b / s.course) - 1
    )
      return null
    const [[a, b], [c, d]] = f.points
    const start = poolPosition(anchor.a, s.course)
    const span = poolPosition(anchor.b, s.course) - start
    const frac = (position - start) / span
    if (!(frac >= 0 && frac <= 1)) return null
    dx = (c - a) * 1000
    dy = (d - b) * height
    x = a * 1000 + frac * dx
    y = b * height + frac * dy
    if (f.head && Number.isFinite(f.d) && !weakMatch(f)) {
      const offset = (position - poolPosition(f.d, s.course)) / span
      x = f.head[0] * 1000 + dx * offset
      y = f.head[1] * height + dy * offset
    }
  }
  if (!(x >= 0 && x <= 1000 && y >= 0 && y <= height && Math.hypot(dx, dy) > 0)) return null
  return { x, y, angle: (Math.atan2(dy, dx) * 180) / Math.PI }
}

export function gapLabel(d, current) {
  const diff = d - current
  return Math.abs(diff) < 0.05
    ? 'level'
    : Math.abs(diff).toFixed(1) + ' m ' + (diff > 0 ? 'ahead' : 'behind')
}
