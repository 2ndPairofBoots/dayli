import { speeds, weakMatch } from './metrics.js'

// A track is a continuous run, not a list of checkpoints. Keep only race-relative
// seconds and cumulative metres when saving it for comparison in another pool.
const maxGap = 0.26
const maxSpeed = 5 // allow dives and push-offs, reject tracking jumps
const sources = new Set(['cap', 'rope', 'demo'])

// Check both sides: a new calibration must still be reachable from the
// preceding sample, and leave enough time to reach the next reviewed mark.
function reachable(d, t, [a, begin], [b, end]) {
  return Number.isFinite(d) && Number.isFinite(t) && t > begin && t < end &&
    d >= a && d < b && d - a <= maxSpeed * (t - begin) && b - d <= maxSpeed * (end - t)
}

function position(s, f, projection) {
  if (weakMatch(f) || (f.score != null && !(Number.isFinite(f.score) && f.score >= 0.7 && f.score <= 1)))
    return
  if (Number.isFinite(f.d)) {
    return { d: f.d, source: s.demo ? 'demo' : f.pool ? 'rope' : 'cap', seg: f.seg }
  }
  // The reviewed broadcast has sparse wall scales but more frequent cap
  // observations. Never use the focus crop or propagate a missing cap.
  if (!s.nationals || !projection || f.seg != null || !['Reviewed cap', 'Template match'].includes(f.origin))
    return
  const [x, y] = f.head ?? []
  if (!(x >= 0 && x <= 1 && y >= 0 && y <= 1)) return
  const { base, wall, pixelsPerM, direction } = projection
  const offset = (640 * x - wall) / pixelsPerM
  if (Math.abs(direction) !== 1 || !(offset >= 0 && offset <= (base === 100 ? 25 : 5))) return
  return { d: base + direction * offset, source: 'rope', seg: `rope-${base}-${direction}` }
}

export function collectTracks(s, m, marks, projections) {
  const tracks = []
  const breaks = new Set(s.events.filter(e => ['Cut', 'Turn begins', 'Push-off'].includes(e.type)).map(e => e.f))
  const start = s.frames[m.start].t
  let run, seg, split = 0, lastTime = 0, previous = [0, 0]
  for (let i = m.start + 1; i < m.finish; i++) {
    const f = s.frames[i]
    const t = f.t - start
    if (!Number.isFinite(t) || t <= lastTime) {
      run = null
      continue
    }
    lastTime = t
    while (split < marks.length && t >= marks[split][1]) {
      previous = marks[split++]
      run = null
    }
    if (split === marks.length) break
    const sample = position(s, f, projections.get(i))
    // The reviewed mark wins, including where a cap and a wall touch differ.
    if (!sample || !reachable(sample.d, t, previous, marks[split])) {
      run = null
      continue
    }
    if (breaks.has(i) || seg !== sample.seg || run?.source !== sample.source || t - previous[1] >= maxGap) {
      seg = sample.seg
      run = { source: sample.source, points: [] }
      tracks.push(run)
    }
    previous = [sample.d, t]
    run.points.push(previous)
  }
  return tracks
}

// Reconstruct local fits from positions on load. Leave old split-only references
// intact, and discard a corrupt trace rather than invalidating the wall times.
export function withTracks(marks, tracks) {
  if (!Array.isArray(tracks) || !tracks.length || !marks.length) return marks
  const rows = []
  let split = 0, previous = [0, 0]
  for (const run of tracks) {
    if (!sources.has(run?.source) || !Array.isArray(run.points) || !run.points.length) return marks
    const start = rows.length
    for (const point of run.points) {
      if (!Array.isArray(point)) return marks
      const [d, t] = point
      if (rows.length > start && (t >= marks[split][1] || t - previous[1] >= maxGap)) return marks
      while (split < marks.length && t >= marks[split][1]) previous = marks[split++]
      if (split === marks.length || !reachable(d, t, previous, marks[split])) return marks
      rows.push({ d, t, seg: start, source: run.source, split })
      previous = point
    }
  }
  const fits = speeds(rows, 0.5)
  const result = []
  split = 0
  for (const [i, row] of rows.entries()) {
    while (split < row.split) result.push(marks[split++])
    const [a, begin] = marks[split - 1] ?? [0, 0]
    const [b, end] = marks[split]
    const speed = fits[i].speed
    result.push([row.d, row.t, {
      source: row.source, run: row.seg, speed: speed <= maxSpeed ? speed : null,
      average: (b - a) / (end - begin),
    }])
  }
  return result.concat(marks.slice(split))
}

// Look up the active interval without rescanning a whole recording per paint.
export function paceAt(points, t) {
  if (!Number.isFinite(t) || t < 0 || !points?.length) return null
  const [finish, total] = points.at(-1)
  if (!Number.isFinite(total) || total <= 0 || !Number.isFinite(finish) || finish <= 0) return null
  if (t >= total) return { time: total, distance: finish, speed: null, source: 'finished' }
  let lo = 0, hi = points.length
  while (lo < hi) {
    const mid = (lo + hi) >>> 1
    if (points[mid][1] <= t) lo = mid + 1
    else hi = mid
  }
  const [a, begin, left] = points[lo - 1] ?? [0, 0]
  const [b, end, right] = points[lo]
  if (!(begin <= t && t < end && b >= a && Number.isFinite(b))) return null
  const u = (t - begin) / (end - begin)
  const distance = a + (b - a) * u
  if (left && (t === begin || left.run === right?.run)) {
    const speed = t === begin ? left.speed :
      left.speed == null || right.speed == null ? null : left.speed + u * (right.speed - left.speed)
    return { time: t, distance, speed, source: left.source }
  }
  // Maintain continuous position through holes, but never estimate local speed
  // across a lost cap, cut or new calibration. Report the timed split average.
  const average = left?.average ?? right?.average
  return {
    time: t, distance, speed: average ?? (b - a) / (end - begin),
    source: points.length === 1 ? 'finish' : average != null && t > begin ? 'gap' : 'split',
  }
}
