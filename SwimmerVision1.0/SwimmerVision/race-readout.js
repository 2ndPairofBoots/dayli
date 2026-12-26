import { raceClock } from './pace-line.js'
import { identityBreaks } from './identity-review.js'

const el = id => document.getElementById(id)
function write(id, text) {
  if (el(id).textContent !== text) el(id).textContent = text
}
const seconds = x => Number.isFinite(x) ? x.toFixed(2) + ' s' : '—'
let prior, cuts, coverage, lastMaps, stops
export function liveReadout(s, m, i, maps) {
  if (prior !== m || lastMaps !== maps) {
    prior = m
    lastMaps = maps
    stops = new Map(identityBreaks(s).map(row=>[row.frame,row.label]))
    cuts = s.events.filter(e => e.type === 'Cut').map(e => s.frames[e.f]?.t)
    const count = s.frames.filter(f => f.head).length
    const lane = s.frames.filter(f=>f.laneGuide).length
    const scale = Array.from(maps.values()).filter(map=>map.selected).length
    coverage = count + '/' + s.frames.length + ' frames with cap position' +
      (lane ? ' · ' + lane + ' lane estimates · ' + scale + ' with automatic scale' : '') +
      (stops.size ? ' · ' + stops.size + ' tracking stops' : '')
    el('reviewFrame').onclick = () => {
      if (s.demo) document.querySelector('[data-tab=validation]').click()
      else el('select').click()
    }
    write('raceName', s.athlete || (s.demo ? 'Synthetic demo' : 'Selected video'))
    write('raceMethod', s.demo ? 'Simulated · no athlete data' : coverage)
    write('reviewFrame', s.demo ? 'View validation' : 'Check cap position')
  }
  const f = s.frames[i]
  const stop = stops.get(i)
  write('reviewFrame', s.demo ? 'View validation' : stop ? 'Select cap again' : 'Check cap position')
  const elapsed = raceClock(s,m,i)
  const split = m.laps.findLast(l => l.b <= i)
  const lap = m.samples[i].lap
  const nearCut = cuts.some(t => Math.abs(t - f.t) < .5)
  const pace = el('paceStrip').dataset
  write('raceElapsed', seconds(elapsed))
  write('raceLength', elapsed == null ? (i < m.start ? 'Before start' : i > m.finish && Number.isInteger(m.finish) ? 'After finish' : 'Mark start to time') :
    (lap ? 'Length ' + lap + ' of ' + s.race / s.course : 'Check wall marks') + ' · ' + (s.result ? 'Approx. cue' : 'Race clock'))
  write('raceSplit', split ? seconds(split.seconds) : '—')
  write('splitSource', split ? 'L' + split.lap + ' · ' + (s.demo ? 'Simulation' : split.method || 'Video marks') : 'No completed length')
  write('raceMap', pace.coverage || (f.laneGuide ? 'Ropes only · no scale' : 'Tracking evidence'))
  write('raceLead', pace.gap ? 'Est. ' + pace.gap : '')
  write('raceEvidence', s.demo ? 'Simulated movement' : (nearCut ? 'Camera cut nearby · ' : '') +
    (f.laneGuide ? 'Experimental · check both ropes · ' : '') +
    (stop ? stop + ' · confirm identity before resuming' :
     !f.head ? 'Identity unconfirmed' : f.score < .7 ? 'Weak match · verify cap' :
      f.origin === 'Local match' ? 'Local cap match · verify identity' :
      f.origin === 'Template match' ? 'Cap match · verify identity' : f.origin || 'Check cap position'))
}
