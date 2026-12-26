import { sameShot } from './identity-review.js'
import { finite, weakMatch } from './metrics.js'
import { boundaries, shotNames } from './nationals.js'

const gap = shotNames.indexOf('Underwater · gap')
const inGap = (s, i) => s.nationals && i >= boundaries[gap] && i < boundaries[gap + 1]

// Average cap travel over the first half-second after feet leave the wall.
// A centered speed window can include the turn; a whole pullout includes the kick.
function pushSpeed(s, lap, cuts, calibrated) {
  const { push, out, turn, b } = lap
  const start = s.frames[push]
  if (lap.lap === 1 || !calibrated(start)) return
  const end = Math.min(out ?? Infinity, turn ?? Infinity, b ?? s.frames.length - 1)
  for (let j = push + 1; j <= end; j++) {
    const f = s.frames[j], prev = s.frames[j - 1]
    const dt = f.t - prev.t
    if (!calibrated(f) || f.seg !== start.seg || cuts.includes(j) ||
        !(dt > 0 && dt < 0.26) || f.d < prev.d) return
    const seconds = f.t - start.t
    if (seconds >= 0.5 - 1e-6) {
      if (j - push >= 2 && f.d > start.d) return { speed: (f.d - start.d) / seconds, seconds }
      return
    }
  }
}

// Rebuild once per metrics refresh (including edits), not on every video frame.
export function breaststrokeReview(s, m) {
  if (s.stroke !== 'Breaststroke') return
  const cuts = s.events.filter(e => e.type === 'Cut').map(e => e.f)
  const rows = m.laps.map(l => {
    const { lap, a, b, push, out, turn } = l
    const from = lap === 1 ? 'Water entry' : 'Push-off'
    const base = (lap - 1) * s.course
    const calibrated = f => f?.seg != null && finite(f.d) && !weakMatch(f) &&
      f.d >= base && f.d <= base + s.course
    const within = s.events.filter(e => e.f >= (a ?? 0) && e.f < (b ?? s.frames.length))
    const duplicate = type => within.filter(e => e.type === type).length > 1
    const invalid = duplicate(from) || duplicate('Breakout') ||
      push <= a || out <= a || push >= b || out >= b ||
      push >= out || push >= turn || out >= turn
    const row = { lap, from, push, out, invalid }
    if (invalid) return row
    // Wall contact is not feet leaving the wall. Keep this separate even if
    // a broadcast supplies a reviewed rope scale at emergence.
    if (finite(l.breakTime) && l.breakTime > 0 && sameShot(a, out, cuts)) {
      row.review = {
        lap, a, b: out, seconds: l.breakTime,
        distance: calibrated(s.frames[out]) && l.breakDistance > 0 ? l.breakDistance : null,
      }
    }
    const uw = m.segments.find(r => r.lap === lap && r.name === 'Underwater')
    if (finite(uw?.seconds) && uw.seconds > 0 && sameShot(push, out, cuts)) {
      row.seconds = uw.seconds
      if (calibrated(s.frames[push]) && calibrated(s.frames[out]) && uw.d > 0)
        row.distance = uw.d
    }
    row.speed = pushSpeed(s, l, cuts, calibrated)
    return row
  })
  const fallback = rows.find(r => r.review?.distance)?.review ?? rows.find(r => r.review)?.review

  return i => {
    const { phase, lap } = m.samples[i]
    const row = rows[lap - 1]
    const f = s.frames[i]
    let state = phase
    let evidence = 'Event markers'
    if (row?.invalid || !m.wallsComplete) state = 'Unknown'
    else if (phase === 'Underwater') {
      // The image plane on a tracking anchor describes the camera, not
      // submersion. Only the preset also annotates individual submerged caps.
      const submerged = s.nationals && f.head && f.seg == null && !weakMatch(f) &&
        f.medium === 'Underwater' && i < row?.out && sameShot(i, row.out, cuts)
      const marked = i === row?.push || (row?.seconds && i >= row.push && i < row.out)
      const kick = s.events.some(e => e.type === 'Kick' && e.f === i && !(i >= row?.out))
      if (marked || kick || submerged)
        evidence = marked ? 'Marked pullout' : kick ? 'Marked kick' : 'Submerged cap · est.'
      else state = 'Unknown'
    } else if (phase === 'Surface') {
      evidence = i >= row?.out && sameShot(row.out, i, cuts) ? 'After breakout' : 'Stroke markers · est.'
    }
    if (state === 'Unknown') evidence = inGap(s, i) ? 'Underwater camera · cap unconfirmed' : 'Check swimmer and events'
    if (s.demo) evidence = 'Simulation'
    const fix = !m.wallsComplete ? 'Check Wall events' : row?.invalid ? 'Check marker order' :
      !finite(row?.push) ? `Add event: ${row?.from ?? 'Water entry'}` :
      !finite(row.out) ? 'Add event: Breakout' : !row.seconds ? 'Use one camera shot' : null
    return { state, evidence, row, fix, review: row?.review ?? fallback }
  }
}

let previous, read
export function paintBreaststroke(s, m, i, showRange) {
  const el = id => document.getElementById(id)
  const write = (id, text) => {
    const node = el(id)
    if (node.textContent !== text) node.textContent = text
  }
  if (previous !== m) {
    previous = m
    read = breaststrokeReview(s, m)
    el('breaststrokeReview').hidden = !read
  }
  if (!read) return
  const { state, evidence, row, fix, review } = read(i)
  const { lap, seconds, distance, speed } = row ?? {}
  const value = (x, unit) => finite(x) ? `${x.toFixed(2)} ${unit}` : '—'
  write('pulloutLabel', `Breaststroke${lap ? ` · L${lap}` : ''}`)
  write('pulloutState', state)
  write('pulloutEvidence', evidence)
  write('pulloutTime', value(seconds, 's'))
  write('pulloutTiming', seconds ? `${row.from} → breakout${s.nationals ? ' · est.' : ''}` : fix)
  write('pulloutDistance', value(distance, s.unit))
  write('pulloutScale', distance ? 'Cap travel · est.' : 'Track cap with two landmarks')
  write('pulloutSpeed', value(speed?.speed, s.unit + '/s'))
  write('pulloutWindow', lap === 1 ? 'Dive start · no wall push' : speed ?
    `First ${value(speed.seconds, 's')} avg · est.` : 'Track 0.5 s from feet off wall')
  const jump = el('pulloutJump')
  jump.hidden = !review
  if (review) {
    write('pulloutRange', `Review L${review.lap} · ${review.lap === 1 ? 'Start' : 'Wall'} → breakout`)
    write('pulloutEstimate', `Est. ${value(review.seconds, 's')}` +
      (review.distance ? ` · ${review.distance.toFixed(1)} ${s.unit}` : ''))
    write('pulloutOrigin', review.lap === 1 ? 'Includes dive' : 'Includes turn')
    jump.onclick = () => showRange(review.a, review.b)
  } else jump.onclick = null
}
