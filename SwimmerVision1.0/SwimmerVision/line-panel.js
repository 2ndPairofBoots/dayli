import { poolCamera, cameraStarts } from './pool-cameras.js'
import { buildWallMaps, startSide } from './pool-auto.js'
import { laneAt, laneLine, poolPosition } from './lane-map.js'
import { waterPainter } from './water-line.js'
import { autoPace } from './auto-pace.js'
import { broadcastLine, sideCamera, sideStarts, sideLine, relativeSideLine } from './broadcast-surface.js'
import { laneEditor } from './lane-editor.js'
import { workspaceRace } from './compare.js'
import { addRace, raceName } from './personal.js'
import { fmt, personalMarks } from './performance.js'
import {
  filmReference,
  reviewTiming,
  paceAt,
  gapLabel,
  projectedLine,
  raceClock,
  prepareProjection,
} from './pace-line.js'
import './line-panel.css'

const el = (id) => document.getElementById(id)
const selectors = ['paceA', 'paceB'].map(el)
const panel = el('pacePanel')
const strip = el('paceStrip')
const note = el('paceNote')
const status = el('paceStatus')
let archive

const paceSources = {
  cap: 'Tracked cap',
  rope: 'Cap + rope estimate',
  demo: 'Simulation',
  split: 'Split only · avg',
  finish: 'Finish only · avg',
  gap: 'Gap · split avg',
  finished: 'Finished',
}

function showPace(row, reading) {
  row.hidden = !reading
  if (!reading) return
  const { time, distance, speed, source } = reading
  const value = speed == null ? '— m/s' : speed.toFixed(2) + ' m/s'
  const clock = fmt(time)
  const text = `${clock.includes(':') ? clock : clock + ' s'} · ${distance.toFixed(2)} m · ${value}`
  if (row.children[1].textContent !== text) row.children[1].textContent = text
  const label = paceSources[source] + (speed == null && source !== 'finished' ? ' · position only' : '')
  if (row.dataset.source !== source) row.dataset.source = source
  if (row.lastChild.textContent !== label) row.lastChild.textContent = label
}

async function ranked() {
  const day = await (await fetch('/atlas/latest.json')).json()
  return (await fetch('/atlas/' + day + '/races.json')).json()
}

function guide(line, k) {
  const { x, y, angle, half = 54 } = line
  const dash = k ? 'stroke-dasharray="10 7"' : ''
  return `<g class="referenceLine" transform="translate(${x} ${y}) rotate(${angle})">
    <path d="M0 -${half}V${half}" stroke="#021425" stroke-opacity=".66" stroke-width="8" ${dash}/>
    <path d="M0 -${half}V${half}" stroke="white" stroke-width="4" ${dash}/>
    <text y="${-half - 8}" fill="white" stroke="#061525" stroke-width="5" paint-order="stroke" text-anchor="middle" font-size="23" font-weight="bold" transform="rotate(${-angle} 0 -62)">${k ? 'B' : 'A'}</text></g>`
}

// Draw a ruler in pool coordinates, even before a comparison is selected.
function scaleGuide(map, course, height, preset, side) {
  if (side) return scaleMark(sideLine(side, side.distance, height), poolPosition(side.distance, course))
  const step = map.b - map.a <= 6 ? 1 : map.b - map.a <= 25 ? 5 : 10
  const distances = [map.a]
  for (let d = (Math.floor(map.a / step) + 1) * step; d < map.b; d += step) {
    if (Math.min(d - map.a, map.b - d) > 0.5 * step) distances.push(d)
  }
  distances.push(map.b)
  return distances
    .map((d) => {
      const line = laneLine(map, course, d, height, preset || map.points?.some(([x, y]) => x < 0 || x > 1 || y < 0 || y > 1))
      return scaleMark(line, d)
    })
    .join('')
}
function scaleMark(line, d) {
  if (!line) return ''
  const { x, y, angle, half } = line
  const r = (angle * Math.PI) / 180
  const labelX = x + 0.68 * half * Math.sin(r),
    labelY = y - 0.68 * half * Math.cos(r)
  return `<g class="scaleMark" pointer-events="none">
      <path transform="translate(${x} ${y}) rotate(${angle})" d="M0 -${half}V${half}" stroke="#94ffec" stroke-width="2" stroke-dasharray="5 4"/>
      <text x="${labelX}" y="${labelY}" text-anchor="middle" fill="#bafff5" font-weight="bold" font-size="17" stroke="#091e2b" paint-order="stroke" stroke-width="4">${Number(d.toFixed(2))} m</text>
    </g>`
}

export function linePanel(paint, seek, people, getFrame, changed, pickCap) {
  const painter = waterPainter(el('video'), el('overlay'))
  const auto = autoPace(paint, pickCap)
  const live = document.createElement('div')
  live.id = 'paceLive'
  live.title = 'Local speed fits up to 0.5 s of continuous positions. Gaps use estimated distance and a split average.'
  live.hidden = true
  live.innerHTML = ['Video', 'A', 'B'].map(label =>
    `<div hidden><b>${label}</b><span></span><small></small></div>`).join('')
  panel.querySelector('.paceChoices').after(live)
  const [videoPace, ...referencePace] = live.children
  const style = el('paceStyle')
  const scale = el('showScale')
  style.onchange = scale.onchange = () => paint()
  const editor = laneEditor(paint, getFrame, () => {
    frames = null
    changed()
  })
  let s,
    m,
    key,
    source,
    timing,
    marks,
    projections,
    frames,
    generation = 0
  let detected = new Map()
  const wallSide = el('poolSide')
  wallSide.add(new Option('Auto · marked start or finish', 'auto'), 0)
  wallSide.onchange = () => {
    if (wallSide.value === 'auto') delete s.startSide
    else s.startSide = wallSide.value
    detected = buildWallMaps(s)
    frames = null
    scale.checked = !!wallSide.value
    changed()
    paint()
  }
  const requested = new WeakSet()
  function refreshWalls(data) {
    wallSide.value = startSide(data) || (data.startSide === undefined ? 'auto' : '')
    detected = buildWallMaps(data)
    if ((data.nationals || data.cameraTest) && !data.poolViews && !requested.has(data)) {
      requested.add(data)
      fetch('/api/pool-views/' + encodeURIComponent(data.key))
        .then((r) => (r.ok ? r.json() : []))
        .then((rows) => {
          if (!Array.isArray(rows)) return
          data.poolViews = rows
          if (data === s) {
            detected = buildWallMaps(s)
            frames = null
            paint()
          }
        })
        .catch(() => requested.delete(data))
    }
  }
  const options = new Map()
  const storeKey = () => 'sv-log-v1:' + key
  const read = () => {
    const list = JSON.parse(localStorage.getItem(storeKey()) || '[]')
    if (!Array.isArray(list)) throw Error('Cannot read saved races.')
    return list
  }
  function insert(id, label, data) {
    if (!data.length || options.has(id)) return
    options.set(id, data)
    const detail = data.some(p => p[2]) ? 'local pace' : data.length === 1 ? 'finish only' : data.length + ' times'
    for (const select of selectors) {
      const option = new Option(label + ' · ' + data.at(-1)[1].toFixed(2) + ' s · ' + detail, id)
      option.dataset.reference = label
      select.add(option)
    }
  }
  async function load() {
    const ticket = ++generation
    const previous = selectors.map((x) => x.value)
    options.clear()
    for (const select of selectors) select.length = 1
    status.textContent = ''
    try {
      for (const p of people())
        for (const r of p.races) {
          if (r.id !== s.filmId)
            insert('review:' + r.id, 'Local · ' + p.name + ' · ' + r.title, filmReference(r.localTiming, s))
          insert('film:' + r.id, 'Film · ' + p.name + ' · ' + r.title, filmReference(r.timing, s))
        }
      for (const row of read().reverse()) {
        const name = raceName(row)
        insert('local:' + name, name, savedMarks(row))
      }
    } catch {
      status.textContent = 'Some saved times could not be read. Check Race data.'
    }
    const restore = () =>
      selectors.forEach((x, i) => {
        if (options.has(previous[i]) && !x.value) x.value = previous[i]
      })
    restore()
    paint()
    try {
      const data = await (archive ??= ranked())
      if (ticket !== generation) return
      for (const r of data[key]?.rows || []) {
        if (r.review || r.split || r.lead) continue
        const times = [...(r.checks || []), [s.race, r.seconds]]
        if (times.some(([d, t], i) => !Number.isFinite(d) || !Number.isFinite(t) ||
          !(d > (times[i - 1]?.[0] || 0) && t > (times[i - 1]?.[1] || 0))))
          continue
        insert('archive:' + r.ref, 'Archive · ' + r.name + (r.date ? ' · ' + r.date : ''), times)
      }
      restore()
      paint()
    } catch {
      archive = null
      status.textContent = 'Rankings unavailable. Enter times or use a saved race.'
    }
  }
  const reset = () => {
    auto.set(false)
    scale.checked = false
    editor.stop()
    selectors.forEach((x) => (x.selectedIndex = 0))
    el('paceForm').reset()
    status.textContent = ''
    paint()
  }
  function update(data, metrics) {
    const hadMarks = marks?.length
    const nextKey = [
      data.course === 50 ? 'LCM' : 'SCM',
      el('division').value,
      data.race,
      data.stroke.toUpperCase(),
    ].join('-')
    const changed = data !== s || nextKey !== key
    s = data
    editor.update(s)
    refreshWalls(s)
    m = metrics
    projections = null
    frames = null
    key = nextKey
    marks = []
    timing = undefined
    if (changed) {
      scale.checked = false
      generation++
      selectors.forEach((x) => (x.length = 1))
      el('paceForm').reset()
      status.textContent = ''
    }
    try {
      source = workspaceRace(s, m)
      const splits = personalMarks(source.times, s.race, s.course)
      projections = prepareProjection(s)
      timing = reviewTiming(s, m, projections)
      marks = timing ? filmReference(timing, s) : splits
      el('paceToggle').title = 'Compare the video with a saved race or entered times'
    } catch (e) {
      el('paceToggle').title = e.message
      el('paceNote').textContent =
        s.unit === 'm' && [25, 50].includes(s.course) ? e.message : 'Pace lines require a 25 m or 50 m pool.'
    }
    el('paceEvent').textContent = s.race + ' ' + s.unit + ' · ' + s.stroke
    panel.classList.toggle('missingTimes', !marks.length)
    panel.classList.toggle('unsupportedPool', s.unit !== 'm' || ![25, 50].includes(s.course))
    if ((changed || !hadMarks) && !panel.hidden && marks.length) load()
  }
  el('division').addEventListener('change', () => {
    if (s) {
      update(s, m)
      paint()
    }
  })
  el('paceToggle').onclick = () => {
    editor.stop()
    panel.hidden = !panel.hidden
    el('paceToggle').setAttribute('aria-expanded', String(!panel.hidden))
    if (!panel.hidden) {
      auto.set(true)
      if (document.querySelector('.views').dataset.mode === 'replay')
        document.querySelector('.viewMode [data-mode="source"]').click()
      if (marks.length) load()
    }
    paint()
  }
  el('paceClear').onclick = reset
  for (const select of selectors)
    select.onchange = () => {
      const other = selectors.find((x) => x !== select)
      if (select.value && other.value === select.value) other.value = ''
      paint()
    }
  function savedMarks(row) {
    const splits = personalMarks(row.text, s.race, s.course)
    // An edited log entry must not reuse an earlier swim's tracking.
    if (row.source !== 'Video' || !splits.every(([d, t]) => Math.abs(row.localTiming?.marks?.[d] - t) <= 0.00051))
      return splits
    const points = filmReference(row.localTiming, s)
    return points.length ? points : splits
  }
  el('paceForm').onsubmit = (e) => {
    e.preventDefault()
    try {
      const fromVideo = e.submitter === el('saveVideoTime')
      const text = fromVideo ? source.times : el('paceTimes').value
      const name = el('paceName').value || (fromVideo ? source.label : '')
      const rows = addRace(read(), key, text, name, fromVideo ? 'Video' : 'Entered times')
      const row = rows.at(-1)
      if (fromVideo && timing) row.localTiming = timing
      const times = savedMarks(row)
      localStorage.setItem(storeKey(), JSON.stringify(rows))
      const id = 'local:' + raceName(row)
      insert(id, raceName(row), times)
      if (!fromVideo) (selectors[0].value ? selectors[1] : selectors[0]).value = id
      status.textContent = 'Saved ' + raceName(row) + ' in Race data.'
      el('paceForm').reset()
      paint()
    } catch (err) {
      status.textContent = err.message
    }
  }
  window.addEventListener('storage', (e) => {
    if (!panel.hidden && e.key === storeKey()) load()
  })
  el('paceJump').onclick = () => {
    const i = +el('stage').dataset.frame
    // Inspection visits single-marker windows too. During a comparison
    // jump to a full scale when available.
    const targets =
      scale.checked || !s.nationals ? frames : frames.filter((k) => !sideStarts.includes(k) || laneAt(s, k))
    const target = targets.find((n) => n > i) ?? targets[0]
    if (target != null) seek(target)
  }
  function render(i, height, picking) {
    auto.configure(s, marks.length, picking)
    strip.hidden = true
    live.hidden = true
    strip.dataset.gap = ''
    strip.dataset.coverage = ''
    if ((panel.hidden && !auto.enabled) || panel.classList.contains('unsupportedPool')) {
      painter.clear()
      auto.clear()
      return ''
    }
    const drawing = editor.draw(i, height, picking)
    if (drawing !== undefined || picking) {
      painter.clear()
      auto.clear()
      return drawing ?? ''
    }
    const active = panel.hidden || !marks.length ? [] : selectors.map((x) => options.get(x.value))
    const t = marks.length ? raceClock(s, m, i) : null
    const reading = paceAt(marks, t)
    const current = reading?.distance
    const references = active.map(points => paceAt(points, t))
    if (reading && !panel.hidden) {
      live.hidden = false
      showPace(videoPace, reading)
      referencePace.forEach((row, k) => showPace(row, references[k]))
    }
    const jump = el('paceJump')
    projections ??= prepareProjection(s)
    if (!panel.hidden && !frames) {
      const mapped = new Set(s.laneMaps?.filter((m) => !m.group || m.seed === m.f).map((m) => m.f))
      for (const k of detected.keys())
        if (!detected.has(k - 1) && !poolCamera(s, k) && !laneAt(s, k)) mapped.add(k)
      if (s.nationals) for (const k of [...cameraStarts, ...sideStarts]) mapped.add(k)
      frames = s.frames.flatMap((f, k) => (mapped.has(k) || f.pool || f.points?.length === 2 ? [k] : []))
    }
    jump.hidden = !frames?.length || !(scale.checked || active.some(Boolean))
    const custom = laneAt(s, i)
    const preset = !custom && poolCamera(s, i)
    const lane = custom || (!preset && detected.get(i))
    const map = lane || preset
    const side = !map ? sideCamera(s, i) : null
    const range = map ? map.a + '–' + map.b + ' m' : ''
    strip.dataset.coverage = map
      ? (map.selected ? 'Lane mapped' : map.automatic ? 'Detected wall' : 'Pool mapped') +
        ' · ' + range + (map.trackedWall ? ' · optical flow' : map.estimated ? ' · interpolated' : '') +
        (map.inferredSide ? ' · side inferred' : '')
      : side ? 'Local scale estimate' : 'Timing only'
    const f = s.frames[i]
    const pool = f.pool ?? projections.get(i)
    const frame = pool ? { ...f, pool } : f
    let relative = false
    function project(d) {
      if (lane) return laneLine(lane, s.course, d, height, true)
      const exact = (s.nationals && broadcastLine(s, i, frame, d, height)) || projectedLine(s, frame, d, height)
      if (exact || map || side || pool || f.points?.length || !s.nationals) return exact
      const line = relativeSideLine(s,i,current,d,height)
      if (line) {
        relative = true
        return { ...line, relative:true }
      }
    }
    const mode = auto.draw(s, i, height, reading, references, project, !panel.hidden && scale.checked)
    if (mode === 'cap' && !map && !side) strip.dataset.coverage = 'Cap position · no distance scale'
    if (relative) strip.dataset.coverage = 'Cap relative · estimated from adjacent rope marks'
    if (panel.hidden) {
      painter.clear()
      return ''
    }
    const evidence = map?.inliers
      ? ' · ' +
        map.inliers +
        '/' +
        map.features +
        ' features · ' +
        map.residual.toFixed(1) +
        ' px fit' +
        (map.anchored ? ' · seed checked' : ' · short estimate')
      : map?.ropes
        ? ' · ' + map.ropes + ' ropes · ' + map.residual.toFixed(1) + ' px fit'
        : ''
    const gapReason =
      s.nationals && i >= 316 && i < 464
        ? 'Underwater · no reliable rope scale'
        : !startSide(s) && (s.poolViews?.length || s.frames[i].laneWall)
          ? 'Confirm the starting end for this angle. Automatic scale needs a visible wall and 5 m ropes.'
          : s.frames[i].laneGuide
            ? 'Lane found · waiting for a verified scale'
          : 'No distance scale in this shot.'
    const inspection = scale.checked
      ? map
        ? (map.name || (map.group ? 'Tracked camera' : 'Mapped lane')) +
          ' · ' +
          map.a +
          '–' +
          map.b +
          ' m from start wall' +
          (map.inferredSide ? ' · side inferred from event' : '') +
          (map.automatic ? ' · assumes 5 m rope ends' : '') +
          evidence +
          (map.gap >= 0
            ? ' · one point estimated'
            : map.estimated
              ? ' · interpolated'
              : map.support
                ? ' · adjacent features'
                : '') +
          (map.partial || map.points?.some(([x, y]) => x < 0 || x > 1 || y < 0 || y > 1)
            ? ' · corner outside picture · visible ropes only'
            : '')
        : side
          ? poolPosition(side.distance, s.course) + ' m marker · approximate scale within 2.5 m'
          : gapReason
      : ''
    let svg = scale.checked && (map || side) ? scaleGuide(map, s.course, height, !lane, side) : ''
    if (!active.some(Boolean) || current == null) {
      painter.clear()
      note.textContent = inspection || (mode === 'cap'
        ? relative ? 'Following the cap between rope marks · approximate angle.' : 'Following the cap · position only.'
        : mode === 'scale' ? 'Video pace · calibrated position'
        : mode === 'split' ? 'Dashed line · estimated from race times'
        : mode === 'rail' ? 'Timing only · the line returns when the cap or pool marks are visible.'
        : !auto.enabled ? 'Auto pace is off. Select a comparison or turn it back on.'
        : !marks.length ? 'Tap Auto track, then the cap. No wall marks needed.'
        : i < m.start ? 'Auto pace starts at the race signal.' : 'Past the finish.')
      return svg
    }
    strip.hidden = false
    el('currentTick').style.left = (100 * current) / s.race + '%'
    const visible = new Set()
    let mounted = false
    const labels = []
    const comparisons = []
    active.forEach((times, k) => {
      const tick = el(k ? 'tickB' : 'tickA')
      tick.hidden = !times
      if (!times) return
      const d = references[k].distance
      tick.style.left = (100 * d) / s.race + '%'
      const line = project(d)
      if (line) {
        mounted = true
        if (style.value === 'guide' || map?.underwater) svg += guide(line, k)
        else if (painter.draw(line, k, height, frame, style.value === 'gold')) visible.add(k)
      }
      const gap = t >= times.at(-1)[1] ? 'finished' : gapLabel(d, current)
      labels.push((k ? 'B' : 'A') + ' ' + gap)
      const ref = selectors[k].selectedOptions[0].dataset.reference
      comparisons.push(ref + ' · ' + gap + (times.length === 1 ? ' (finish only)' : ''))
    })
    painter.finish(visible)
    strip.dataset.gap = comparisons.join(' / ')
    if (!mounted) strip.dataset.coverage = map ? 'Outside ' + range + ' · timing only' : 'Timing only'
    else if (!map && !side) strip.dataset.coverage = relative ? 'Cap-relative estimate' : 'Local scale estimate'
    el('paceReadout').textContent = 'Gap ≈ ' + labels.join('   ·   ')
    jump.hidden = !frames.length
    note.textContent =
      (inspection ? inspection + ' · ' : map?.underwater ? 'Underwater · approximate rope plane · ' : '') +
      (lane
        ? mounted
          ? lane.selected
            ? 'Selected lane · estimated 5 m scale' + (lane.inferredSide ? ' · side inferred' : '')
            : lane.estimated
            ? lane.automatic
              ? 'Estimated wall from ropes'
              : 'Mapped lane · estimated pan'
            : lane.automatic
              ? 'Detected wall'
              : 'Mapped lane'
          : 'Outside mapped area · strip only'
        : relative && mounted
          ? 'Estimated gap from cap and adjacent rope marks'
        : mounted
          ? map?.estimated || side || (pool && !f.pool) || (!pool && s.nationals && !f.points)
            ? 'Estimated camera scale'
            : 'Scaled camera frame'
          : frames.length
            ? 'Outside scale · strip only'
            : 'Timing only · no visible distance scale')
    return svg
  }
  return {
    update,
    render,
    detected: () => detected,
    pick: editor.pick,
    stop: editor.stop,
    waterActive: () => !strip.hidden && style.value !== 'guide' && !!el('source').querySelector('.waterLine'),
  }
}
