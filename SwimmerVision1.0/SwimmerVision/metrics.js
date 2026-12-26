import {phaseMarkers} from './stroke-phases.js'
import { poolIntervals, reviewTypes, markTypes } from './pool-review.js'

export const finite = Number.isFinite
export const mean = (xs) => {
  const ys = xs.filter(finite)
  return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : null
}
export const peak = (xs) => xs.reduce((a, b) => (finite(b) && (!finite(a) || b > a) ? b : a), null)
export const alternating = (s) => ['Freestyle', 'Backstroke'].includes(s)
export const markerTypes = (s) => [
  'Start',
  'Water entry',
  'Breakout',
  'Breath',
  ...phaseMarkers(s),
  ...(alternating(s)
    ? ['Left entry', 'Right entry']
    : [s === 'Butterfly' ? 'Both hands' : 'Extension']),
  'Kick',
  'Turn begins',
  'Wall',
  'Push-off',
  'Finish',
  'Cut',
]
export function frameAt(frames, t) {
  let a = 0,
    b = frames.length
  while (a < b) {
    let m = (a + b) >> 1
    if (frames[m].t <= t + 0.000001) a = m + 1
    else b = m
  }
  return Math.max(0, a - 1)
}
// Match scores are screening thresholds, not calibrated probabilities.
export const automaticMatch = origin => origin === 'Template match' || origin === 'Local match'
export const weakMatch = f => automaticMatch(f.origin) &&
  (!finite(f.score) || f.score < 0.7)
export function speeds(frames, window = 0.64) {
  return frames.map(({ t, d, seg }, i) => {
    if (!finite(d)) return {}
    let a = i,
      b = i
    while (
      a > 0 &&
      frames[a - 1].seg === seg &&
      finite(frames[a - 1].d) &&
      t - frames[a - 1].t <= window / 2 + 0.00001 &&
      frames[a].t - frames[a - 1].t < 0.26
    )
      a--
    while (
      b + 1 < frames.length &&
      frames[b + 1].seg === seg &&
      finite(frames[b + 1].d) &&
      frames[b + 1].t - t <= window / 2 + 0.00001 &&
      frames[b + 1].t - frames[b].t < 0.26
    )
      b++
    if (b - a < 2 || frames[b].t - frames[a].t < window * 0.45) return {}
    let x = 0,
      y = 0,
      xy = 0,
      xx = 0,
      n = b - a + 1,
      q = 1
    for (let k = a; k <= b; k++) {
      let f = frames[k],
        dt = f.t - t
      if (weakMatch(f) || !finite(dt) || (k > a && f.t <= frames[k - 1].t)) return {}
      x += dt
      y += f.d
      xy += dt * f.d
      xx += dt * dt
      q = Math.min(q, f.score ?? 0)
    }
    let speed = (xy - (x * y) / n) / (xx - (x * x) / n)
    return finite(speed) && speed >= 0 ? { speed, a, b, q } : {}
  })
}
export function compute(s, window = 0.64) {
  let { frames: F, course, unit, stroke, race } = s,
    events = [...s.events].sort((a, b) => a.f - b.f)
  if (F.some(f => finite(f.d) && weakMatch(f)))
    F = F.map(f => weakMatch(f) ? { ...f, d: null } : f)
  const by = (type) => events.filter((e) => e.type === type),
    start = by('Start')[0]?.f,
    finish = by('Finish')[0]?.f
  const cuts = by('Cut').map((e) => e.f),
    end = F.length - 1,
    lengths = race / course
  // A Wall has no distance label. If one is missing we cannot tell which
  // length it ended. Keep valid boundaries for stroke analysis only.
  const markedWalls = by('Wall').map((e) => e.f)
  const walls = markedWalls.filter((f, i) =>
    Number.isInteger(f) && f >= 0 && f <= end && f !== markedWalls[i - 1] &&
    f > (start ?? -1) && f < (finish ?? F.length),
  )
  const wallsComplete = walls.length === lengths - 1 && walls.length === markedWalls.length
  const clock = new Map()
  const resultTimes = s.result?.times ?? s.official
  if (resultTimes && start === (s.result?.start ?? 261) && lengths === resultTimes.length) {
    clock.set(start, 0)
    resultTimes.forEach((t, k) => {
      const endpoint = k === lengths - 1 ? finish : wallsComplete ? walls[k] : undefined
      if (endpoint === start + Math.round(t * 30)) clock.set(endpoint, t)
    })
  }
  const elapsed = (a, b) =>
    clock.has(a) && clock.has(b)
      ? clock.get(b) - clock.get(a)
      : finite(a) && finite(b)
        ? F[b].t - F[a].t
        : null
  // Match raceClock: a moved contact uses video time, while untouched
  // contacts retain their result times. Adjacent laps share one timestamp.
  const raceInterval = (a, b) =>
    clock.size && finite(a) && finite(b)
      ? elapsed(start, b) - elapsed(start, a)
      : elapsed(a, b)
  const contiguous = (a, b) => finite(a) && finite(b) && !cuts.some((x) => a < x && x <= b)
  const delta = (a, b) =>
    contiguous(a, b) &&
    finite(F[a].d) &&
    finite(F[b].d) &&
    F[b].d >= F[a].d &&
    F[a].seg === F[b].seg
      ? F[b].d - F[a].d
      : null
  const rate = (d, t) => (finite(d) && t > 0 ? d / t : null)
  const source = s.demo ? 'Synthetic' : s.nationals ? 'TV clock / split markers' : 'Visible events'
  const raceMethod = (a, b) => {
    if (!resultTimes) return source
    if (clock.has(a) && clock.has(b)) return 'Meet results · broadcast cues'
    if ((a !== start && clock.has(a)) || clock.has(b)) return 'Meet results and video timestamps'
    return 'Video timestamps'
  }
  let samples = speeds(
    F.map((x, i) => ({ ...x, seg: x.seg + '-' + cuts.filter((c) => c <= i).length })),
    window,
  )
  let laps = [],
    segments = [],
    cycles = [],
    halves = [],
    primary = s.apex
      ? 'Cap apex'
      : alternating(stroke)
        ? 'Left entry'
        : stroke === 'Butterfly'
          ? 'Both hands'
          : 'Extension'
  const markers = events.filter((e) => [primary, 'Right entry'].includes(e.type))
  const crossing = (d, a, b) => {
    if (!finite(a) || !finite(b)) return
    for (let i = a + 1; i <= b; i++)
      if (
        finite(F[i - 1].d) && finite(F[i].d) &&
        F[i - 1].d < d &&
        F[i].d >= d &&
        F[i].seg === F[i - 1].seg &&
        contiguous(i - 1, i) &&
        F[i].t - F[i - 1].t < 0.26
      )
        return i
  }
  function segment(lap, name, a, b, d = delta(a, b), method = 'Calibrated endpoints') {
    if (!finite(a) || !finite(b) || b <= a) return
    let seconds = elapsed(a, b)
    let row = {
      lap,
      name,
      a,
      b,
      seconds,
      d,
      speed: rate(d, seconds),
      method: s.demo ? 'Synthetic' : finite(d) ? method : 'Timing only',
    }
    segments.push(row)
    return row
  }
  const total = segment(
    'All',
    'Whole race',
    start,
    finish,
    race,
    resultTimes ? raceMethod(start, finish) : 'Visible cue and finish',
  )
  const boundaries = [start, ...walls, finish]
  for (let n = 0; n < boundaries.length - 1; n++) {
    let lap = wallsComplete ? n + 1 : null,
      a = boundaries[n],
      b = boundaries[n + 1]
    let lo = a ?? (n ? null : 0),
      hi = b ?? end
    if (!finite(lo) || hi < lo) continue
    let within = events.filter((e) => e.f >= lo && e.f <= hi)
    let first = (type) => within.find((e) => e.type === type)?.f
    let out = first('Breakout'),
      push = first(n ? 'Push-off' : 'Water entry'),
      turn = first('Turn begins')
    let kicks = within.filter((e) => e.type === 'Kick' && e.f >= (push ?? lo) && e.f < (out ?? hi))
    let tempo =
      kicks.length > 1 && contiguous(kicks[0].f, kicks.at(-1).f)
        ? (60 * (kicks.length - 1)) / elapsed(kicks[0].f, kicks.at(-1).f)
        : null
    let entries = markers.filter(
      (e) => e.f >= lo && e.f < (b ?? end + 1) && e.f >= (out ?? lo) && e.f < (turn ?? end + 1),
    )
    let base = entries.filter((e) => e.type === primary)
    for (let k = 1; k < base.length; k++) {
      let x = base[k - 1].f,
        y = base[k].f,
        seconds = elapsed(x, y)
      let opp = entries.filter((e) => e.type === 'Right entry' && e.f > x && e.f < y)
      // In this review all observed cap intervals are under two seconds.
      // A missing peak must not turn a double interval into a single slow stroke.
      if (
        !contiguous(x, y) ||
        seconds <= 0 ||
        seconds > (s.apex ? 2 : 5) ||
        (alternating(stroke) && opp.length !== 1)
      )
        continue
      if (
        within.some(
          (e) =>
            ['Water entry', 'Push-off', 'Kick', 'Turn begins'].includes(e.type) &&
            e.f >= x &&
            e.f <= y,
        )
      )
        continue
      let d = delta(x, y)
      cycles.push({
        lap,
        a: x,
        b: y,
        seconds,
        cpm: 60 / seconds,
        d,
        speed: rate(d, seconds),
        opposite: opp[0]?.f,
        oppositePct: alternating(stroke) && opp.length===1 ? 100*elapsed(x,opp[0].f)/seconds : null,
        method: s.apex
          ? finite(d) && F[x].pool
            ? 'Cap peaks · wall / rope scale'
            : 'Estimated cap apex interval'
          : source,
      })
    }
    if (!wallsComplete) continue
    let lc = cycles.filter((c) => c.lap === lap)
    let seconds = raceInterval(a, b),
      cumulative = elapsed(start, b)
    if (kicks.length > 1 && finite(tempo))
      segments.push({
        lap,
        name: 'Kick tempo · ' + tempo.toFixed(1) + ' kicks/min',
        a: kicks[0].f,
        b: kicks.at(-1).f,
        seconds: elapsed(kicks[0].f, kicks.at(-1).f),
        method: source,
      })
    let breakout = segment(
      lap,
      n ? 'Wall to breakout' : 'Start to breakout',
      a,
      out,
      finite(out) &&
        finite(F[out].d) &&
        finite(a) &&
        F[out].d >= n * course &&
        F[out].d <= lap * course
        ? F[out].d - n * course
        : null,
      'Wall + calibrated cap',
    )
    let uw = segment(lap, 'Underwater', push, out)
    let surface = segment(lap, 'Surface', out, turn ?? b)
    let m = unit === 'm' ? 1 : 1 / 0.9144
    const localMark = (distance) => !s.nationals && unit === 'm' && [25,50].includes(course)
      ? first(distance + ' m mark') : undefined
    const mark15 = localMark(15), mark45 = localMark(45)
    let split15 = segment(
      lap,
      'To 15 m',
      a,
      mark15 ?? crossing(n * course + 15 * m, a, b ?? end),
      15 * m,
      finite(mark15) ? 'Reviewed 15 m' : 'First crossing',
    )
    if (n)
      segment(
        lap,
        'Exit · 5 m',
        a,
        localMark(5) ?? crossing(n * course + 5 * m, a, b ?? end),
        5 * m,
        finite(localMark(5)) ? 'Reviewed 5 m' : 'First crossing',
      )
    if (lap < race / course || (!s.nationals && unit==='m' && course===50))
      segment(
        lap,
        lap < race/course ? 'Approach · 5 m' : '5 m to touch',
        mark45 ?? crossing(lap * course - 5 * m, lo, b),
        b,
        5 * m,
        finite(mark45) ? 'Reviewed 45 m' : 'First crossing',
      )
    laps.push({
      lap,
      a,
      b,
      seconds,
      cumulative,
      speed: rate(course, seconds),
      entries: entries.length,
      count: lc.length,
      cpm: mean(lc.map((c) => c.cpm)),
      dpc: mean(lc.map((c) => c.d)),
      out,
      turn,
      push,
      kicks: kicks.length,
      tempo,
      kickA: kicks[0]?.f,
      kickB: kicks.at(-1)?.f,
      underwater: uw?.speed,
      breakTime: breakout?.seconds,
      breakDistance: breakout?.d,
      split15: split15?.seconds,
      surface: surface?.speed,
      method: raceMethod(a, b),
    })
  }
  const sections = unit === 'm' && [25,50].includes(course)
    ? poolIntervals(laps, events, cycles, F, contiguous, course, crossing, !!s.nationals)
    : []
  const sectors = sections.filter((r) => r.d === 10)
  const middles = sections.filter((r) => r.d === 20)
  if (s.nationals) {
    for (const l of laps) {
      const method = 'Rope mark + wall clock · estimate'
      if (finite(l.mark15)) segment(l.lap, 'To 15 m', l.a, l.mark15, 15, method)
      if (finite(l.mark45)) segment(l.lap, '5 m to touch', l.mark45, l.b, 5, method)
      if (finite(l.mark5)) segment(l.lap, 'Wall to 5 m', l.a, l.mark5, 5, method)
      const prev = laps[l.lap - 2]
      if (contiguous(prev?.mark45, l.mark5))
        segment(
          l.lap,
          'Turn · 5 m in / 5 m out',
          prev.mark45,
          l.mark5,
          10,
          'Rope crossings · estimate',
        )
    }
  }
  const mid = !wallsComplete ? undefined :
    lengths % 2 ? crossing(race / 2, start, finish) : walls[lengths / 2 - 1]
  for (let [name, a, b] of [
    ['First half', start, mid],
    ['Second half', mid, finish],
  ]) {
    if (!finite(a) || !finite(b) || a >= b) continue
    let cs = cycles.filter((c) => c.a >= a && c.b <= b)
    let seconds = raceInterval(a, b)
    halves.push({
      name,
      a,
      b,
      seconds,
      speed: race / 2 / seconds,
      cpm: mean(cs.map((c) => c.cpm)),
      dpc: mean(cs.map((c) => c.d)),
      surface: mean(cs.map((c) => c.speed)),
      method: raceMethod(a, b),
    })
  }
  let max = peak(samples.map((v) => v.speed)),
    maxFrame = samples.findIndex((x) => x.speed === max)
  let last = null,
    ci = 0,
    idx = 0,
    recent
  samples.forEach((v, i) => {
    while (ci < cycles.length && cycles[ci].b <= i) last = cycles[ci++]
    while (idx < events.length && events[idx].f <= i) {
      const event = events[idx++]
      if (!phaseMarkers(stroke).includes(event.type) && event.type !== 'Breath' && !reviewTypes.includes(event.type)) recent = event
    }
    if (!wallsComplete && walls.includes(i)) last = null
    let lap = wallsComplete ? 1 + walls.filter((x) => x <= i).length : null,
      l = laps.find((l) => l.lap === lap)
    let phase =
      finite(start) && i < start
        ? 'Pre-start'
        : i >= finish
          ? 'Finish'
          : i === start
            ? 'Start'
            : walls.includes(i)
              ? 'Turn'
              : i >= l?.turn
                ? 'Turn'
                : i >= l?.out
                  ? 'Surface'
                  : i >= l?.push
                    ? 'Underwater'
                    : finite(l?.a) && l.a <= i
                      ? lap === 1
                        ? 'Start'
                        : 'Turn'
                      : 'Unknown'
    if (!s.demo && phase !== 'Finish' && phase !== 'Pre-start') {
      if (!recent || recent.type === 'Cut') phase = 'Unknown'
      else if (recent.type === 'Kick') phase = 'Underwater'
      else if (!finite(l?.out) && [primary, 'Right entry'].includes(recent.type)) phase = 'Surface'
      else if (!finite(l?.out) && !finite(l?.push) && i !== l?.a && i >= l?.a && !finite(l?.turn))
        phase = 'Unknown'
    }
    if (s.nationals) {
      const mark = events.find((e) => e.f === i && markTypes.includes(e.type))
      if (mark && wallsComplete) v.markDistance = (lap - 1) * course + parseInt(mark.type)
      if (i >= 292 && i < 464 && !F[i].head) phase = 'Unknown'
      if (F[i].medium === 'Underwater' && i < l?.out) phase = 'Underwater'
      v.sector = sectors.find((r) => i >= r.a && i < r.b)
      v.direct = cycles.find((c) => finite(c.d) && F[c.a].pool && i >= c.a && i < c.b)
    }
    if (s.apex && recent?.type === 'Cap apex' && i - recent.f > 60) phase = 'Unknown'
    Object.assign(v, {
      phase,
      lap,
      cycle: last?.lap === lap && contiguous(last.a, i) ? last : null,
    })
  })
  return {
    wallsComplete,
    samples,
    laps,
    cycles,
    halves,
    segments,
    sectors,
    middles,
    total,
    max,
    maxFrame,
    start,
    finish,
    window,
  }
}
export function comparisons(s, m) {
  return s.checks.map(({ type, at, value }) => {
    let l = m.laps.find((l) => l.lap === at)
    // A validation residual must compare the mark's frame time against the
    // result, even when an incomplete wall sequence hides the last lap.
    const endpoint = at === s.race / s.course ? m.finish : l?.b
    let observed =
      type === 'Landmark'
        ? s.frames[at]?.d
        : type === 'Official split'
          ? (s.nationals || s.result) && finite(m.start) && finite(endpoint)
            ? s.frames[endpoint].t - s.frames[m.start].t
            : at === s.race / s.course
              ? m.total?.seconds
              : l?.cumulative
          : type === 'Entries'
            ? l?.entries || null
            : l?.out
    return { type, at, value, observed, error: finite(observed) ? observed - value : null }
  })
}
