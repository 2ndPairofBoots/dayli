import {mountFilmLibrary} from './film-library.js'
import {linePanel} from './line-panel.js'
import {cameraRequest} from './pool-auto.js'
import {liveReadout} from './race-readout.js'
import {paintBreaststroke} from './breaststroke-review.js'
import './breaststroke-review.css'
import {identityBreaks, mergeTracking, sameShot} from './identity-review.js'
import {stereoPanel} from './stereo-panel.js'
import {mountReview} from './review-panel.js'
import {screenPoses} from './quality.js'
import {weakMatch} from './metrics.js'
import {workspaceRace} from './compare.js'
import './style.css'
import './broadcast.css'
import {
  createIcons,
  PanelsTopLeft,
  ChartNoAxesColumn,
  ShieldCheck,
  Download,
  Upload,
  Video,
  ScanLine,
  Maximize,
  Box,
  Orbit,
  RotateCcw,
  SkipBack,
  StepBack,
  Play,
  Pause,
  StepForward,
  SkipForward,
  Repeat2,
  Flag,
  X,
  PersonStanding,
  Bone,
  Waypoints,
  ScanEye,
  Waves,
  Timer,
  Hash,
  Settings2,
  Gauge,
  Activity,
  MoveHorizontal,
  Route,
  Layers,
  Clapperboard,
  ArrowRight,
} from 'lucide'
import { sample, names } from './sample.js'
import { finite, compute, markerTypes, frameAt } from './metrics.js'
import './race-search.css'
import { watchBoard } from './board-scan.js'
import { reviewTiming } from './pace-line.js'
import { keepFilm, removeFilm, saveReview, restoreFilm } from './local-films.js'
import { mountSearch } from './race-search.js'
import { linkedReview } from './linked-review.js'
import { stabilizeReview } from './review-motion.js'
import { markTypes, reviewTypes } from './pool-review.js'
import { fmt, time, escape, table, report, validation, archive } from './reports.js'
import { viewport, glb } from './rig.js'
import { chart } from './chart.js'
import { broadcast, renderFocus } from './broadcast.js'
import {
  focusTrack,
  boundaries,
  shotNames,
  link,
  splits,
  nationals as originalBroadcast,
} from './nationals.js'

const $ = (id) => document.getElementById(id),
  all = (q) => [...document.querySelectorAll(q)]
const drawIcons = () =>
  createIcons({
    icons: {
      PanelsTopLeft,
      ChartNoAxesColumn,
      ShieldCheck,
      Download,
      Upload,
      Video,
      ScanLine,
      Maximize,
      Box,
      Orbit,
      RotateCcw,
      SkipBack,
      StepBack,
      Play,
      Pause,
      StepForward,
      SkipForward,
      Repeat2,
      Flag,
      X,
      PersonStanding,
      Bone,
      Waypoints,
      ScanEye,
      Waves,
      Timer,
      Hash,
      Settings2,
      Gauge,
      Activity,
      MoveHorizontal,
      Route,
      Layers,
      Clapperboard,
      ArrowRight,
    },
  })
const icon = (n) => '<i data-lucide="' + n + '"></i>'
const click = (id, fn) => ($(id).onclick = fn)
let s,
  m,
  i = 0,
  range,
  loop = false,
  plot,
  tab = 'workspace',
  sel,
  editor,
  view,
  timer
const video = $('video'),
  other = $('other'),
  dialog = document.querySelector('dialog')
let layers = { avatar: true, skeleton: true, trail: false, confidence: false }
try {
  view = viewport($('stage'))
} catch (e) {
  console.error(e)
}
function toast(t) {
  $('toast').textContent = t
  $('toast').hidden = false
  clearTimeout(timer)
  timer = setTimeout(() => ($('toast').hidden = true), 5000)
}
function modal(title, html, fn) {
  video.pause()
  dialog.querySelector('h2').textContent = title
  $('form').innerHTML = html
  $('form').onsubmit = (e) => {
    e.preventDefault()
    if (fn?.(Object.fromEntries(new FormData(e.target))) !== false) dialog.close()
  }
  if (!dialog.open) dialog.showModal()
}
click('close', () => dialog.close())
const submit = (t, extra = '') =>
  '<div class="end">' + extra + '<button class="primary">' + t + '</button></div>'
const field = (title, name, v, min = 0, max = 1e6, step = 1) =>
  '<label>' +
  title +
  '<input type="number" required name="' +
  name +
  '" value="' +
  v +
  '" min="' +
  min +
  '" max="' +
  max +
  '" step="' +
  step +
  '"></label>'
const select = (title, name, list, val) =>
  '<label>' +
  title +
  '<select name="' +
  name +
  '">' +
  list
    .map(
      (x, k) =>
        '<option value="' +
        k +
        '" ' +
        (x === val ? 'selected' : '') +
        '>' +
        escape(x) +
        '</option>',
    )
    .join('') +
  '</select></label>'
async function work(title, fn) {
  $('busy').hidden = false
  $('busy').firstElementChild.textContent = title
  try {
    await fn()
  } catch (e) {
    console.error(e)
    toast(e.message)
  } finally {
    $('busy').hidden = true
  }
}
async function post(path, body) {
  const json = !(body instanceof FormData)
  let res = await fetch('/api/' + path, {
    method: 'POST',
    headers: {
      'X-SwimmerVision': 'local',
      ...(json ? { 'Content-Type': 'application/json' } : {}),
    },
    body: json ? JSON.stringify(body) : body,
  })
  let d = await res.json()
  if (!res.ok) throw Error(d.error)
  return d
}
// Reuse open reviews in this tab, including temporary imports.
const filmSessions = new Map()
let savedNationals
const filmLibrary = mountFilmLibrary($('filmLibrary'), (...args) => reviewFilm(...args), async (id, kept) => {
  if (kept) {
    try {
      await removeFilm(id)
    } catch {
      throw Error('Saved video could not be removed. Check browser storage and try again.')
    }
  }
  filmSessions.delete(id)
  if (s?.filmId === id) delete s.filmId
})
let disposePlayer
function changeTab(name) {
  lines.stop()
  disposePlayer?.()
  disposePlayer = null
  if (name !== 'broadcast') filmLibrary.stop()
  $('onlineReview').hidden = true
  $('onlineReview').replaceChildren()
  $('raceFinder').hidden = !['workspace','broadcast','online'].includes(name)
  for (const b of all('nav button')) b.hidden = name === 'online' && ['summary','validation'].includes(b.dataset.tab)
  document.querySelector('header .actions').hidden = name === 'broadcast' || name === 'online'
  tab = name
  $('meetPlayer')?.pause()
  document.querySelector('.heading').hidden = name === 'broadcast' || name === 'online'
  $('notice').hidden = name === 'broadcast' || name === 'online' || !$('notice').textContent
  for (let b of all('nav button')) {
    $(b.dataset.tab).hidden = b.dataset.tab !== name
    const active = b.dataset.tab === (name === 'online' ? 'workspace' : name)
    b.classList.toggle('active', active)
    if (active) b.setAttribute('aria-current', 'true')
    else b.removeAttribute('aria-current')
  }
  video.pause()
  if (name === 'workspace') {
    replot()
    paint()
  }
  if (name === 'summary') $('summary').innerHTML = report(s, m)
  if (name === 'validation') {
    $('validation').innerHTML = validation(s, m)
    click('reference', reference)
  }
  window.scrollTo(0, 0)
}
all('nav button').forEach((b) => (b.onclick = () => changeTab(b.dataset.tab)))
function replot() {
  if (tab === 'workspace') plot = chart(s, m, seek, (k) => seek(s.events[k].f))
}
new ResizeObserver(() => {
  if (s && m && tab === 'workspace') {
    replot()
    paint()
  }
}).observe($('graph'))
const updateReview = mountReview({
  jump: (a,b) => {
    showRange(a,b)
    $('source').scrollIntoView({block:'center'})
  },
  edit: (candidate) => eventEditor(null,candidate),
  saveBatch: (events,frame) => commitEvents(events,frame),
  current: () => i,
})
const lines = linePanel(paint,seek,filmLibrary.people,()=>i,()=>saveLocalReview(),quickPick)
function saveLocalReview() {
  if (s?.kept && s.filmId) saveReview(s,i).catch(()=>toast('Changes could not be saved. Check browser storage.'))
}
function indexVideo(file){
  const form=new FormData()
  form.append('file',file)
  return post('import',form)
}
let previewFrames
$('smoothReplay').onchange = () => {
  previewFrames = null
  paint()
}
function refresh() {
  saveLocalReview()
  if (s.nationals) focusTrack(s)
  previewFrames = null
  $('smoothLabel').hidden = !!s.demo
  m = compute(s, +$('window').value)
  if (s.kept && s.filmId) {
    try { filmLibrary.setReference(s.filmId,reviewTiming(s,m)) }
    catch(err) {toast(err.message)}
  }
  lines.update(s,m)
  updateReview(s,m)
  $('quickSplits').hidden = !m.sectors.length
  $('quickSplits').querySelector('div').replaceChildren(...m.sectors.map(row => {
    const button = document.createElement('button')
    button.textContent = 'L' + row.lap + ' · ' + row.name + ' · ' + fmt(row.seconds) + ' s · ' + fmt(row.speed) + ' m/s'
    button.title = row.method
    button.onclick = () => {
      showRange(row.a,row.b)
      $('source').scrollIntoView({block:'center'})
    }
    return button
  }))
  $('title').textContent =
    (s.athlete ? s.athlete + ' · ' : '') + s.race + ' ' + s.unit + ' ' + s.stroke
  $('badge').textContent = s.demo
    ? 'Demo race'
    : s.result ? '2026 Nationals · timed final' : s.cameraTest ? '2026 Nationals · camera test' : s.nationals
      ? '2026 Nationals'
      : s.excerpt
        ? 'Broadcast clip'
        : 'Local video'
  buildShots()
  $('details').innerHTML =
    '<span>' +
    icon('waves') +
    s.course +
    ' ' +
    s.unit +
    ' pool</span><span>' +
    icon('hash') +
    (s.lane != null ? 'Lane ' + s.lane : s.frames.some(f => f.laneGuide) ? 'Lane auto-mapped · verify ropes' : 'Lane unassigned') +
    '</span><span>' +
    icon('clapperboard') +
    fmt((s.frames.length - 1) / s.frames.at(-1).t, 1).replace('.0', '') +
    ' fps</span><button id="setup" title="Race settings">' +
    icon('settings-2') +
    '</button>'
  click('setup', () => settings(false))
  $('notice').textContent = [
    !finite(m.start) && 'No start cue · video-relative time',
    !finite(m.finish) && 'Finish unmarked',
    finite(m.finish) &&
      s.events.filter((e) => e.type === 'Wall').length < s.race / s.course - 1 &&
      'Missing wall contacts · review length numbering',
    !s.demo &&
      !s.frames.some((f) => f.head) &&
      'Pause and click the swimmer’s cap to find the lane and start tracking',
  ]
    .filter(Boolean)
    .join('   /   ')
  $('notice').hidden = !$('notice').textContent
  $('events').innerHTML =
    '<div class="sectionHeading"><h2>Event log</h2><p>Click a row to edit · ' +
    s.events.length +
    ' markers</p></div>' +
    table(
      ['Event', 'Time', 'Frame', 'Source', ''],
      s.events.map((e, k) => [
        'data-edit="' + k + '"',
        e.type,
        time(s.frames[e.f].t),
        e.f,
        e.source,
        '<button data-jump="' + e.f + '">Jump</button>',
      ]),
    )
  replot()
  paint()
  drawIcons()
  if (tab !== 'workspace') changeTab(tab)
}
function openRace(data, frame = 0) {
  stopLanePreview()
  saveLocalReview()
  video.pause()
  plot = null
  if (s?.nationals) savedNationals = s
  if (s?.filmId) filmSessions.set(s.filmId,{data:s,frame:i})
  s = data
  // Older saved sessions may still contain projections from marginal matches.
  for (const frame of s.frames) if (weakMatch(frame)) delete frame.d
  if (s.division || s.nationals) $('division').value = s.division || 'F'
  stereoPanel(s,()=>i,seek)
  followMode(!!(s.nationals || s.filmId))
  i = frame
  loop = false
  range = null
  sel = null
  $('calibration').hidden = true
  document.querySelector('.pickMsg').hidden = true
  $('loop').classList.remove('on')
  other.hidden = !s.extra
  other.removeAttribute('src')
  if (s.extra) other.src = s.extra
  video.src = s.url
  video.onloadedmetadata = () => {
    video.playbackRate = parseFloat($('rate').value)
    seek(frame)
  }
  video.onseeked = () => {
    if (video.paused) paint()
  }
  video.onerror = () => toast('Video decoding failed. Try Chrome or Edge with H.264 playback.')
  refresh()
  changeTab('workspace')
}
function demo() {
  let data = sample()
  data.checks = [
    { type: 'Official split', at: 1, value: 26.4 },
    { type: 'Entries', at: 1, value: 35 },
    { type: 'Breakout', at: 2, value: 756 },
    { type: 'Landmark', at: 108, value: 11.4 },
  ]
  openRace(data, 257)
}
function paint() {
  if (!m) return
  let f = s.frames[i],
    v = m.samples[i],
    c = v.cycle,
    u = s.unit
  $('time').textContent = time(f.t)
  $('frame').textContent = 'Frame ' + String(i).padStart(4, '0')
  $('trackStatus').textContent = s.nationals
    ? f.head
      ? f.origin === 'Local match'
        ? 'Lane 6 · Local cap match'
        : f.origin === 'Template match'
          ? 'Lane 6 · Cap match'
          : f.origin === 'Reviewed cap' || f.origin === 'Manual'
            ? 'Lane 6 · Reviewed cap'
            : 'Lane 6 · Cap match'
      : f.focus
        ? 'Lane 6 · Estimated area'
        : 'No confirmed position'
    : s.demo
      ? 'Synthetic video'
      : f.head
        ? 'Cap · ' + fmt(f.score * 100, 0) + '% match'
        : 'No cap track'
  $('poseStatus').textContent = s.demo ? 'Synthetic' : f.joints ? 'Inferred' : f.poseIssue ? 'Withheld' : 'Gap'
  $('gap').hidden = !$('focusView').hidden || (!!view && !!f.joints)
  if (!view) $('gap').textContent = 'Enable WebGL 2 for the 3D replay'
  const frames = $('smoothReplay').checked ? (previewFrames ??= stabilizeReview(s)) : s.frames
  if (frames[i].previewCorrections?.length) $('poseStatus').textContent='Inferred · smoothed outlier'
  if ($('focusView').hidden) view?.update(frames, i, layers)
  else {
    $('raceClock').textContent =
      finite(m.start) && i >= m.start && i <= m.finish
        ? 'Race ≈ ' + time(f.t - s.frames[m.start].t)
        : 'Video ' + time(f.t)
  }
  if (!$('shots').hidden) {
    let j = s.events.filter((e) => e.type === 'Cut' && e.f > 0 && e.f <= i).length
    $('shotChoice').selectedIndex = j
    $('shotTime').textContent = s.excerpt ? 'Source ' + time(f.pts) : 'Shot ' + (j + 1)
  }
  $('stage').dataset.frame = i
  plot?.(i, range)
  let height = (1000 * video.videoHeight) / video.videoWidth || 562.5
  let point = (p, color) =>
    '<circle cx="' +
    p[0] * 1000 +
    '" cy="' +
    p[1] * height +
    '" r="9" fill="' +
    color +
    '" stroke="#102235" stroke-width="3"/>'
  let head = sel?.head ?? f.head,
    marks = sel?.points ?? f.points
  let svg = ''
  if (head) {
    let x = head[0] * 1000,
      y = head[1] * height,
      r = s.demo ? 49 : (sel?.radius ?? f.radius ?? 0.03) * 1150
    svg =
      '<g transform="translate(' +
      x +
      ' ' +
      y +
      ')" stroke="#59ffda" stroke-width="4" fill="none">' +
      [0, 90, 180, 270]
        .map((a) => '<path transform="rotate(' + a + ')" d="M-' + r + ' ' + (13 - r) + 'v-13h13"/>')
        .join('') +
      '</g>'
  }
  const guide = sel ? previewGuide : f.laneGuide
  if (guide && head && $('mapTools').hidden) {
    const [a,b,c,d] = guide.map(([x,y]) => [x*1000,y*height].join(','))
    svg = '<g class="swimmerLane" pointer-events="none">' +
      '<polygon points="' + [a,b,c,d].join(' ') + '" fill="#59ffda" fill-opacity=".10"/>' +
      '<path d="M' + a + ' L' + b + ' M' + d + ' L' + c +
      '" fill="none" stroke="#59ffda" stroke-width="3" stroke-dasharray="12 6"/></g>' + svg
  }
  const waterline = sel?.waterline ?? s.anchors.find(x=>x.f===f.seg)?.waterline
  if (finite(waterline)) svg += '<path d="M0 '+waterline*height+' h1000" stroke="#ffca66" stroke-width="2" stroke-dasharray="8 5"/>'
  if (marks) svg += marks.map((p) => point(p, '#ffca66')).join('')
  if (f.pool && !sel) {
    const { wall, red } = f.pool,
      y = f.pool.base === 100 ? 249 : 200
    svg +=
      '<path d="M' +
      (wall * 1000) / 640 +
      ' ' +
      ((y - 6) * 1000) / 640 +
      'v19m0 -9.5H' +
      (red * 1000) / 640 +
      'm0 -9.5v19" fill="none" stroke="#ffce76" stroke-width="3"/>'
  }
  if (!head && f.focus && !sel)
    svg +=
      '<ellipse cx="' +
      f.focus[0] * 1000 +
      '" cy="' +
      f.focus[1] * height +
      '" rx="66" ry="39" stroke="#ffce76" fill="none" stroke-width="3" stroke-dasharray="9 6"/>'
  $('overlay').setAttribute('viewBox', '0 0 1000 ' + height)
  const pace = lines.render(i,height,sel)
  liveReadout(s, m, i, lines.detected())
  paintBreaststroke(s, m, i, showRange)
  if (!$('focusView').hidden) renderFocus(video, frames[i], $('source').querySelectorAll('.waterLine, .autoLine'))
  $('overlay').innerHTML = (lines.waterActive() ? '' : svg) + pace
  if (cursor && document.activeElement === $('overlay')) {
    const cross = document.createElementNS('http://www.w3.org/2000/svg','path')
    cross.setAttribute('d','M-15 0H15M0 -15V15')
    cross.setAttribute('stroke','#fff')
    cross.setAttribute('stroke-width','3')
    cross.setAttribute('transform','translate('+cursor[0]*1000+' '+cursor[1]*height+')')
    cross.style.filter='drop-shadow(0px 1px 2px black)'
    $('overlay').append(cross)
  }
  let l = m.laps.find((l) => l.lap === v.lap),
    estimate = v.direct ?? v.sector,
    fallback = !finite(v.speed) && !estimate && finite(l?.speed) && i >= l.a && i <= l.b
  let cards = [
    [
      'gauge',
      'Speed',
      fmt(fallback ? l.speed : (v.speed ?? estimate?.speed)),
      u + '/s',
      fallback
        ? 'Split average'
        : finite(v.speed)
          ? 'Estimate · ' + fmt(m.window) + ' s smoothing'
          : v.direct
            ? 'Cycle average · est.'
            : v.sector
              ? v.sector.name + ' · est.'
              : 'No calibrated window',
      'mint',
    ],
    [
      'activity',
      'Stroke rate',
      fmt(c?.cpm, 1),
      'cycles/min',
      c ? (s.apex ? 'Last cap cycle · est.' : 'Last complete cycle') : 'No complete cycle',
      'purple',
    ],
    [
      'move-horizontal',
      'Distance / cycle',
      fmt(v.sector ? v.sector.dpc : (v.direct?.d ?? c?.d)),
      u,
      v.direct
        ? 'Current cycle · est.'
        : v.sector
          ? '10 m rhythm proxy'
          : c
            ? finite(c.d)
              ? 'Last complete cycle'
              : 'Needs calibration'
            : 'No complete cycle',
      'blue',
    ],
    [
      'route',
      'Distance',
      fmt(f.d ?? v.markDistance),
      u,
      f.pool
        ? 'Rope scale · est.'
        : finite(v.markDistance)
          ? 'Rope crossing · est.'
          : v.lap == null ? 'Check wall marks' : 'Lap ' + v.lap + ' of ' + s.race / s.course,
      'gold',
    ],
    [
      'layers',
      'Race phase',
      v.phase,
      '',
      s.demo
        ? 'Synthetic events'
        : v.phase === 'Unknown'
          ? 'Add phase markers'
          : s.nationals
            ? 'Broadcast estimate'
            : 'Visible events',
      'mint',
    ],
  ]
  if (!$('metrics').children.length) {
    $('metrics').innerHTML = cards
      .map(
        ([ic, label, , , , color], k) =>
          '<button data-metric="' +
          k +
          '"><label><span style="color:var(--' +
          color +
          ')">' +
          icon(ic) +
          '</span>' +
          label +
          '</label><strong></strong><em></em><small></small></button>',
      )
      .join('')
    drawIcons()
  }
  cards.forEach(([, , v, u, h], k) => {
    let card = $('metrics').children[k]
    card.children[1].textContent = v
    card.children[2].textContent = u
    card.children[3].textContent = s.demo && k < 4 ? 'Simulated · ' + h : h
  })
  if (s.extra) {
    let t = f.t + s.offset
    other.hidden = t < 0 || t >= other.duration
    if (!other.hidden) {
      other.playbackRate = video.playbackRate
      if (Math.abs(other.currentTime - t) > (video.paused ? 0.001 : 0.08)) other.currentTime = t
      if (!video.paused && other.paused) other.play().catch(() => {})
    } else other.pause()
  }
}
function seek(k) {
  video.pause()
  i = Math.max(0, Math.min(s.frames.length - 1, k))
  if (video.readyState >= 1) video.currentTime = s.frames[i].t + 0.0001
  if ((sel && i !== sel.f) || $('calibration').querySelector('[data-candidates]')) {
    $('calibration').replaceChildren()
    cancelPick()
  }
  paint()
}
function showRange(a, b) {
  range = [a, b]
  loop = false
  $('loop').classList.remove('on')
  changeTab('workspace')
  seek(a)
}
function tick(t) {
  if (video.paused || video.seeking) return
  if (s.nationals && !loop && t >= 160) {
    seek(4799)
    return
  }
  let k = frameAt(s.frames, t)
  if (loop && range && k >= range[1]) {
    video.currentTime = s.frames[range[0]].t + 0.0001
    k = range[0]
  }
  if (i !== k) {
    i = k
    paint()
  }
}
function watch(now, meta) {
  if (!video.paused) tick(meta?.mediaTime ?? video.currentTime)
  if (video.requestVideoFrameCallback) video.requestVideoFrameCallback(watch)
  else requestAnimationFrame(watch)
}
video.onplay = () => {
  cancelPick()
  $('play').setAttribute('aria-label', 'Pause video')
  $('play').innerHTML = icon('pause')
  drawIcons()
}
video.onpause = () => {
  other.pause()
  $('play').setAttribute('aria-label', 'Play video')
  $('play').innerHTML = icon('play')
  drawIcons()
  paint()
}
video.onended = () => {
  if (loop && range) {
    seek(range[0])
    video.play()
  } else seek(s.frames.length - 1)
}
function play() {
  if (!video.paused) return video.pause()
  if (loop && range && (i < range[0] || i >= range[1])) seek(range[0])
  else if (i === s.frames.length - 1) seek(0)
  video.play().catch((e) => {
    if (e.name !== 'AbortError') toast(e.message)
  })
}
click('play', play)
click('back', () => seek(i - 1))
click('next', () => seek(i + 1))
click('prev', () => seek(s.events.findLast((e) => e.f < i)?.f ?? 0))
click('forward', () => seek(s.events.find((e) => e.f > i)?.f ?? s.frames.length - 1))
$('rate').onchange = (e) => (video.playbackRate = parseFloat(e.target.value))
$('window').onchange = refresh
$('timeline').addEventListener('keydown', (event) => {
  const frames = s.frames
  const positions = {
    ArrowLeft: i - 1, ArrowDown: i - 1, ArrowRight: i + 1, ArrowUp: i + 1,
    Home: 0, End: frames.length - 1,
  }
  if (!(event.key in positions)) return
  event.preventDefault()
  seek(positions[event.key])
})
document.onkeydown = (event) => {
  if (event.defaultPrevented || dialog.open || tab !== 'workspace') return
  if (event.key === 'Escape') { lines.stop(); return cancelPick() }
  if (event.altKey || event.ctrlKey || event.metaKey ||
      event.target.closest?.('button, a, input, select, textarea, summary, [contenteditable]')) return
  if (event.key === ' ') {
    event.preventDefault()
    if (!event.repeat) play()
  } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
    event.preventDefault()
    seek(i + (event.key === 'ArrowLeft' ? -1 : 1))
  }
}
click('loop', () => {
  if (loop) {
    loop = false
    range = null
    $('loop').classList.remove('on')
    paint()
    return
  }
  let points = [
    ...new Set([0, ...s.events.map((e) => e.f), s.frames.length - 1, ...(range ?? [])]),
  ].sort((a, b) => a - b)
  let labels = points.map(
    (k) => time(s.frames[k].t) + ' · ' + (s.events.find((e) => e.f === k)?.type ?? 'Frame ' + k),
  )
  let a = points.indexOf(range?.[0] ?? points.findLast((k) => k <= i)),
    b = points.indexOf(range?.[1] ?? points.find((k) => k > i))
  modal(
    'Loop interval',
    select('Start marker', 'a', labels, labels[a]) +
      select('End marker', 'b', labels, labels[b]) +
      submit('Loop selection', '<button type="button" id="clear">Clear interval</button>'),
    (d) => {
      if (+d.b <= +d.a) {
        alert('Choose a later end marker.')
        return false
      }
      range = [points[d.a], points[d.b]]
      loop = true
      $('loop').classList.add('on')
      seek(range[0])
    },
  )
  click('clear', () => {
    range = null
    dialog.close()
    paint()
  })
})
for (let id of ['showRate', 'showSpeed'])
  click(id, () => {
    $(id).classList.toggle('off')
    replot()
    paint()
  })
for (let [k, label, ic] of [
  ['avatar', 'Avatar', 'person-standing'],
  ['skeleton', 'Skeleton', 'bone'],
  ['trail', 'Trail', 'waypoints'],
  ['confidence', 'Confidence', 'scan-eye'],
]) {
  let btn = document.createElement('button')
  btn.title = label
  btn.innerHTML = icon(ic) + label
  btn.classList.toggle('active', layers[k])
  btn.onclick = () => {
    btn.classList.toggle('active', (layers[k] = !layers[k]))
    paint()
    if (k === 'confidence' && layers[k])
      toast('Joint visibility · green ≥80%, amber ≥50%, red <50%. Demo joints are synthetic.')
  }
  $('layers').append(btn)
}
$('preset').onchange = (e) => view?.preset(e.target.value)
click('reset', () => {
  view?.preset('Orbit')
  $('preset').value = 'Orbit'
})
for (let [id, target] of [
  ['expandVideo', 'source'],
  ['expand3d', 'replay'],
])
  click(id, () =>
    document.fullscreenElement ? document.exitFullscreen() : $(target).requestFullscreen(),
  )
click('add', () => eventEditor())
click('poseStatus', () => {
  let f = s.frames[i]
  let message = s.demo
    ? 'Synthetic joints have prescribed positions. Scores of 1 indicate full coverage of the fixture.'
    : f.joints
      ? 'Model inference · lower of estimated presence and visibility. Low scores mean the model may be guessing.'
      : f.poseIssue ? 'Estimate withheld · '+escape(f.poseIssue) : 'No accepted pose. Select a clear cap, check travel direction and enable local pose inference.'
  modal(
    'Pose · frame ' + i,
    '<p>' +
      message +
      '</p>' +
      (f.joints
        ? table(
            ['Joint', 'Confidence'],
            names.map((n, k) => ['', n, fmt(f.joints[k][3] * 100, 1) + '%']),
          )
        : ''),
  )
})
function eventEditor(k,candidate) {
  let e = s.events[k] ?? candidate ?? { type: 'Breakout', f: i },
    types = markerTypes(s.stroke).map((x) => (s.apex && x === 'Extension' ? 'Cap apex' : x))
  if (s.nationals) types.push(...reviewTypes)
  else if (s.unit === 'm') types.push(...markTypes.filter(type => parseInt(type) < s.course))
  seek(e.f)
  if (s.nationals && e.type === 'Cut' && boundaries.includes(e.f)) {
    toast('Verified broadcast cut · this boundary keeps adjacent shots separate.')
    return
  }
  modal(
    k == null ? 'Add event' : 'Edit event',
    select('Visible event', 'type', types, e.type) +
      field('Source frame (zero-based)', 'f', e.f, 0, s.frames.length - 1) +
      '<p>Changes recompute all intervals. Cuts require a new swimmer selection after the cut.</p>' +
      submit('Save event', k != null ? '<button type="button" id="delete">Remove</button>' : ''),
    (d) => {
      let next = { type: types[d.type], f: +d.f, source: s.demo ? 'Demo edit' : candidate ? 'Reviewed suggestion' : 'Manual' }
      if (markTypes.includes(next.type)) {
        const rest=s.events.filter((_,n)=>n!==k)
        const edges=rest.filter(x=>['Start','Wall','Finish'].includes(x.type))
        const lower=edges.filter(x=>x.f<next.f).at(-1)?.f??-1
        const upper=edges.find(x=>x.f>next.f)?.f??s.frames.length
        const conflict = rest.some(x => x.f > lower && x.f < upper && markTypes.includes(x.type) &&
          (parseInt(x.type) - parseInt(next.type)) * (x.f - next.f) <= 0)
        if(conflict||edges.some(x=>x.f===next.f)){
          alert('Mark each distance once per length in race order. Add any missing wall contacts first.')
          return false
        }
      }
      if (next.type === 'Cap apex') {
        const head = s.frames[next.f].head
        if (head) next.xy = [640 * head[0], 360 * head[1]]
        else if (next.f === e.f && e.xy) next.xy = e.xy
      }
      let list = s.events.filter((_, n) => n !== k)
      if (list.some((x) => x.type === next.type && next.f === x.f)) {
        alert('Already marked on this frame.')
        return false
      }
      commitEvents([...list, next], next.f)
    },
  )
  if (k != null)
    click('delete', () => {
      commitEvents(
        s.events.filter((_, n) => n !== k),
        i,
      )
      dialog.close()
    })
}
function commitEvents(list, k) {
  list.sort((a, b) => a.f - b.f)
  for (let type of ['Start', 'Finish'])
    if (list.filter((e) => e.type === type).length > 1) {
      toast('Only one ' + type + ' marker is supported.')
      return
    }
  if (list.filter((e) => e.type === 'Wall').length >= s.race / s.course) {
    toast('Too many walls for the race length. Use Finish for the last wall.')
    return
  }
  let boundaries = list.filter((e) => ['Start', 'Finish', 'Wall'].includes(e.type))
  if (
    boundaries.some(
      (e, index) =>
        index > 0 &&
        (e.type === 'Start' ||
          boundaries[index - 1].type === 'Finish' ||
          e.f === boundaries[index - 1].f),
    )
  ) {
    toast('Place the start, walls and finish on distinct frames in race order.')
    return
  }
  if (!s.demo && JSON.stringify(cuts(list)) !== JSON.stringify(cuts(s.events))) {
    const preset = s.nationals ? originalBroadcast() : null
    s.frames = mergeTracking(s.frames, [], s.anchors, cuts(list), preset?.frames)
    toast('Cut list changed · rerun tracking.')
  }
  s.events = list
  range = null
  loop = false
  $('loop').classList.remove('on')
  i = k
  refresh()
  seek(k)
}
function cuts(list) {
  return list.filter((e) => e.type === 'Cut').map((e) => e.f)
}
function settings(upload, film) {
  let courses = ['50 m', '25 m', '25 yd'],
    strokes = ['Freestyle', 'Backstroke', 'Breaststroke', 'Butterfly', ...(s.cameraTest && s.stroke==='Medley' ? ['Medley']:[])]
  if (!upload && s.nationals) {
    modal(
      'Maddy Huggins · Lane 6',
      '<p>The 200 m breaststroke final uses the TV clock and published splits. A solid marker is a reviewed cap or a nearby template match. A dashed ellipse estimates the lane area. The camera changes prevent reliable continuous speed and 3D pose.</p>' +
        submit('Browse broadcast'),
      () => {
        changeTab('broadcast')
        $('localBroadcast').open = true
        $('localBroadcast').scrollIntoView({ block: 'start' })
      },
    )
    return
  }
  if (!upload && s.demo) {
    modal(
      'Demo race',
      '<p>100 m freestyle · 50 m pool · Lane 4. This synthetic clip has fixed geometry. Import your own footage to change the setup.</p>' +
        submit('Reset demo', '<button type="button" id="load">Import video</button>'),
      demo,
    )
    click('load', () => settings(true))
    return
  }
  let files =
    '<label>Race footage<input type="file" accept="video/*" name="file" required></label><p id="boardHint" role="status" hidden></p><select id="boardLane" aria-label="Indexed swimmers" hidden></select><details><summary>Optional synchronized view</summary><label>Second angle<input type="file" accept="video/*" name="other"></label>' +
    field('Second video time minus primary (s)', 'offset', 0, -3600, 3600, 'any') +
    '</details>'
  modal(
    upload ? 'Import race video' : 'Race settings',
    (upload ? files : '') +
      '<div class="group">' +
      select('Course', 'course', courses, s.course + ' ' + s.unit) +
      field('Race distance', 'race', s.race, 25, 10000, 25) +
      '</div><div class="group">' +
      select('Stroke', 'stroke', strokes, s.stroke) +
      '<label>Lane number (optional)<input type="number" name="lane" min="0" max="99" step="1" placeholder="Auto if known" value="' +
      (upload ? '' : s.lane ?? '') + '"></label>' +
      '</div>' +
      (upload
        ? '<label class="check"><input type="checkbox" required>I have permission to process this footage.</label>' +
          '<label>Video storage<select name="retention"><option value="temp">This session only</option><option value="keep">Keep video and analysis in this browser</option></select></label>' +
          (!film ? '<label id="localNameLabel" hidden>Swimmer name<input name="localName" maxlength="90" autocomplete="off"></label>' : '') +
          '<p>Saved files stay on this device. Remove the race in Film library to delete its saved copy. Temporary video proxies expire when the local server stops.</p>'
        : s.result ? '<p>Changing this final’s settings clears the linked result, tracking and markers.</p>'
          : '<p>Editing only the lane number keeps your analysis. Changing the course, distance or stroke clears tracking and markers.</p>') +
      submit(
        upload ? 'Load video' : 'Apply settings',
        !s.demo ? '<button id="demo" type="button">Open demo</button>' : '',
      ),
    (d) => {
      if(upload && !film && d.retention==='keep' && !d.localName?.trim()){
        alert('Enter a swimmer name to keep the race in Film library.')
        return false
      }
      let [length, unit] = courses[d.course].split(' ')
      if (+d.race % length) {
        alert('Use a whole number of pool lengths.')
        return false
      }
      let config = {
        course: +length,
        unit,
        race: +d.race,
        stroke: strokes[d.stroke],
        lane: d.lane === '' ? null : +d.lane,
        ...(upload && !film && $('form').dataset.athlete && {athlete:$('form').dataset.athlete}),
        ...(upload && dialog.querySelector('form').dataset.division && {division:dialog.querySelector('form').dataset.division}),
        anchors: [],
        checks: [],
      }
      if (!upload) {
        if (['course', 'unit', 'race', 'stroke'].every(k => config[k] === s[k]) &&
            (!s.result || s.lane === config.lane)) {
          if (s.lane !== config.lane) {
            s.lane = config.lane
            refresh()
          }
          return
        }
        openRace({
          ...s,
          ...config,
          ...(s.result && {result:undefined,athlete:undefined,reference:undefined}),
          laneMaps: [],
          frames: s.frames.map(({ pts, t }) => ({ pts, t })),
          events: s.events.filter((e) => e.type === 'Cut'),
        })
        return
      }
      work('Indexing video and detecting camera cuts…', async () => {
        const clip = await indexVideo(d.file),
          extra = d.other?.size ? await indexVideo(d.other) : null
        const data = {
          ...config,
          ...clip,
          ...(film && {filmId:film.race.id, athlete:film.person.name, division:film.division}),
          events: clip.cuts.map((f) => ({ f, type: 'Cut', source: 'Auto · review' })),
          extra:extra?.url,
          extraFrames: extra?.frames,
          offset: +d.offset,
        }
        let message = film ? 'Select the swimmer’s cap to track this angle. Analyze reopens your work in this tab.' : ''
        if(d.retention==='keep'){
          const race=film?.race ?? {id:crypto.randomUUID(),title:d.file.name.slice(0,140)}
          const name=film?.person.name ?? d.localName.trim()
          const kept={...data,filmId:race.id,athlete:name,kept:true}
          try {
            await keepFilm(race.id,kept,d.file,d.other)
            try { filmLibrary.keep(name,race) }
            catch(error) { await removeFilm(race.id); throw error }
            Object.assign(data,kept)
            message='Saved in Film library. Select the cap for lane follow.'
          } catch(error) {message='Opened for this session only. '+error.message}
        }
        openRace(data)
        if(message)toast(message)
      })
    },
  )
  delete $('form').dataset.division
  delete $('form').dataset.athlete
  if (upload) watchBoard(dialog,film)
  if (upload && !film) {
    const retention=dialog.querySelector('[name=retention]')
    retention.onchange=()=>{ $('localNameLabel').hidden=retention.value!=='keep' }
  }
  if (!s.demo)
    click('demo', () => {
      dialog.close()
      demo()
    })
}
click('upload', () => settings(true))
let laneRequest, previewGuide
function stopLanePreview() {
  laneRequest?.abort()
  laneRequest = null
  previewGuide = null
}
async function previewLane() {
  stopLanePreview()
  const fields = $('trackForm').elements
  const status = $('laneStatus')
  if (!sel.head || sel.points.length || !fields.autoLane.checked || fields.medium.value !== '0') {
    status.textContent = sel.points.length ? 'Using manual distance landmarks.' :
      !sel.head ? 'Click the swimmer’s cap in the video.' :
      fields.medium.value !== '0' ? 'Automatic lane mapping needs an above-water view.' : 'Lane mapping off.'
    promptPick()
    return
  }
  const request = laneRequest = new AbortController()
  status.textContent = 'Looking for ropes around this swimmer…'
  promptPick()
  try {
    const result = await cameraRequest(s, sel.f, request.signal, {head: sel.head})
    if (laneRequest !== request) return
    previewGuide = result?.lane?.points
    status.textContent = previewGuide
      ? 'Estimated lane. Check both boundaries for a skipped rope before tracking.'
      : 'Ropes unclear. You can still track the cap or select a clearer frame.'
  } catch {
    if (laneRequest !== request) return
    status.textContent = 'Lane preview unavailable. You can still track the cap.'
  }
  laneRequest = null
  promptPick()
}
function cancelPick() {
  stopLanePreview()
  sel = null
  $('calibration').hidden = true
  document.querySelector('.pickMsg').hidden = true
  if (s) paint()
}
function quickPick() {
  if (sel?.quick) return cancelPick()
  if (!video.videoWidth || video.seeking) return toast('Wait for the frame to load.')
  video.pause()
  stopLanePreview()
  sel = {quick:true, f:i, points:[]}
  const msg = document.querySelector('.pickMsg')
  msg.hidden = false
  msg.textContent = 'Tap the cap to follow this lane · Esc to cancel'
  paint()
}
function startPick(head, old) {
  if (s.demo) {
    settings(true)
    return
  }
  video.pause()
  sel = { f: i, radius: 0.03, head, points: [], ...old }
  let c = $('calibration')
  c.hidden = false
  c.innerHTML =
    '<div class="sectionHeading"><h2>Tracking · frame ' +
    i +
    '</h2><button id="cancelPick">Close</button></div>' +
    '<form id="trackForm"><div class="group"><label class="check"><input name="autoLane" type="checkbox" ' +
    (sel.autoLane === false ? '' : 'checked') +
    '>Auto-map lane</label><span role="status" id="laneStatus"></span></div>' +
    '<p>Only the cap is needed for tracking. For speed, click two known landmarks and enter their cumulative distances in travel order. Reselect after a cut or turn.</p><div class="group">' +
    field('Point A (' + s.unit + ')', 'a', sel.a ?? 0, 0, s.race, 'any') +
    field('Point B (' + s.unit + ')', 'b', sel.b ?? s.course, 0, s.race, 'any') +
    field('Cap radius (% width)', 'radius', fmt(sel.radius * 100, 1), 0.3, 10, 0.1) +
    select('Image plane', 'medium', ['Above water', 'Underwater'], sel.medium) +
    select(
      'Travel',
      'direction',
      ['Right', 'Left', 'Upright'],
      sel.direction === -1 ? 'Left' : sel.direction === 0 ? 'Upright' : 'Right',
    ) +
    '</div>' +
    '<div class="group"><label class="check"><input name="fixed" type="checkbox" ' +
    (sel.fixed ? 'checked' : '') +
    '>Fixed camera</label><label>Waterline from top (% of frame, optional)<input type="number" name="waterline" min="1" max="99" step="any" value="'+(finite(sel.waterline)?sel.waterline*100:'')+'"></label><label class="check"><input name="pose" type="checkbox" ' +
    (s.pose ? 'checked' : '') +
    '>Infer pose locally</label><label class="check"><input name="both" type="checkbox" ' +
    ((sel.both ?? (s.nationals || s.excerpt)) ? 'checked' : '') +
    '>Both directions within shot</label><button type="button" id="again">Clear clicks</button><button class="primary">Run tracking</button></div></form>' +
    '<div class="group">' +
    s.anchors
      .map((a) => '<button data-anchor="' + a.f + '">Edit frame ' + a.f + '</button>')
      .join('') +
    (old ? '<button id="forget">Remove selection</button>' : '') +
    '</div>'
  click('cancelPick', cancelPick)
  click('again', () => {
    sel.head = null
    sel.points = []
    previewLane()
  })
  $('trackForm').elements.autoLane.onchange = previewLane
  $('trackForm').elements.medium.onchange = previewLane
  $('trackForm').elements.waterline.oninput = (e) => {
    sel.waterline = e.target.value ? e.target.valueAsNumber/100 : null
    paint()
  }
  $('trackForm').elements.radius.oninput = (e) => {
    sel.radius = +e.target.value / 100
    paint()
  }
  for (let btn of all('[data-anchor]'))
    btn.onclick = () => {
      let a = s.anchors.find((a) => a.f === +btn.dataset.anchor)
      seek(a.f)
      startPick(null, structuredClone(a))
    }
  if (old)
    click('forget', () =>
      track(
        s.anchors.filter((a) => a.f !== old.f),
        s.pose,
      ),
    )
  $('trackForm').onsubmit = (e) => {
    e.preventDefault()
    let d = Object.fromEntries(new FormData(e.target))
    if (!sel.head || sel.points.length === 1 || (sel.points.length && +d.a >= +d.b)) {
      toast('Select the cap and either zero or two landmarks with increasing distances.')
      return
    }
    let a = {
      ...sel,
      autoLane: !!d.autoLane,
      a: +d.a,
      b: +d.b,
      medium: ['Above water', 'Underwater'][d.medium],
      fixed: !!d.fixed,
      waterline: d.fixed && d.waterline ? +d.waterline/100 : null,
      both: !!d.both,
      direction: [1, -1, 0][d.direction],
    }
    track([...s.anchors.filter((x) => x.f !== i), a], !!d.pose)
  }
  previewLane()
  c.scrollIntoView({ block: 'nearest' })
}
function promptPick() {
  let n = document.querySelector('.pickMsg')
  n.hidden = false
  n.textContent = !sel.head
    ? 'Click the cap center'
    : !sel.points.length
      ? (previewGuide ? 'Check both ropes · estimated lane' : 'Run tracking or add distance landmarks')
      : sel.points.length === 1
        ? 'Click landmark B'
        : 'Ready · run tracking below'
  paint()
}
function track(anchors, pose) {
  work('Tracking locally · this may take several minutes…', async () => {
    let rows = anchors.length
      ? await post('track', { anchors, key: s.key, cuts: cuts(s.events), pose })
      : []
    const withheld = screenPoses(rows, anchors, s.frames, cuts(s.events))
    const baseline = s.nationals ? originalBroadcast() : null
    s.frames = mergeTracking(s.frames, rows, anchors, cuts(s.events), baseline?.frames)
    if (!s.anchors.length && anchors.length && rows.some(row => row?.head)) followMode(true)
    s.anchors = anchors
    s.pose = pose
    cancelPick()
    refresh()
    toast(
      s.frames.filter((f) => f.head).length +
        ' tracked frames · ' +
        s.frames.filter((f) => f.joints).length +
        ' inferred poses · ' + withheld + ' withheld by pose checks. Review gaps in Validation.',
    )
  })
}
click('select', () => startPick(null, structuredClone(s.anchors.find((a) => a.f === i))))
let cursor
const target = $('overlay')
target.onfocus = () => {
  cursor = [...(sel?.head ?? s.frames[i].head ?? [.5,.5])]
  paint()
}
target.onblur = () => { cursor = null; paint() }
target.onkeydown = e => {
  if (!cursor) return
  const delta = {ArrowRight:[1,0], ArrowLeft:[-1,0], ArrowDown:[0,1], ArrowUp:[0,-1]}[e.key]
  if (!delta && !['Enter',' '].includes(e.key)) return
  e.preventDefault()
  e.stopPropagation()
  video.pause()
  if (!delta) {
    if (!e.repeat) selectPoint([...cursor])
    return
  }
  cursor = cursor.map((v,k)=>Math.min(1,Math.max(0,v+delta[k]*(e.shiftKey?20:1)/
    (k ? video.videoHeight || 360 : video.videoWidth || 640))))
  $('pointPosition').textContent = cursor.map(x=>(x*100).toFixed(1)+'%').join(', ')
  paint()
}
target.onclick = (e) => {
  let box = video.getBoundingClientRect(),
    scale = Math.min(box.width / video.videoWidth, box.height / video.videoHeight)
  let p = [
    0.5 + (e.clientX - box.x - box.width / 2) / (video.videoWidth * scale),
    0.5 + (e.clientY - box.y - box.height / 2) / (video.videoHeight * scale),
  ]
  cursor = null
  selectPoint(p)
}
function selectPoint(p) {
  if (p.some((x) => !finite(x) || x < 0 || x > 1)) return
  if (lines.pick(p)) return
  if (s.demo) {
    toast('Synthetic lane 4 is selected. Import a video to track a different swimmer.')
    return
  }
  if (!sel) return startPick(p)
  if (sel.quick) {
    if (video.seeking || sel.f !== i || s.anchors.length) return cancelPick()
    // One confirmed cap starts a bidirectional run, not a pool calibration.
    const anchor = { f:i, head:p, radius:.03, points:[], autoLane:true,
      a:0, b:s.course, medium:'Above water', fixed:false, both:true, direction:1 }
    cancelPick()
    return track([anchor], false)
  }
  if (!sel.head) sel.head = p
  else if (sel.points.length < 2) sel.points.push(p)
  previewLane()
}
click('export', () => {
  let available = s.frames.some((f) => f.joints)
  modal(
    'Export analysis',
    '<p>Download a ZIP with frame measurements, cycles, splits, phases, events, pose timestamps and settings. Video is excluded.</p><label class="check"><input name="pose" type="checkbox" ' +
      (available ? 'checked' : 'disabled') +
      '>Animated GLB ' +
      (available ? '' : '· no supported poses') +
      '</label>' +
      submit('Download ZIP'),
    (d) => {
      work('Building export…', async () => {
        let bytes = archive(s, m, d.pose ? await glb(s.frames) : null)
        let a = document.createElement('a')
        a.download = 'SwimmerVision-' + (s.demo ? 'demo-' : '') + s.race + s.unit + '.zip'
        a.href = URL.createObjectURL(new Blob([bytes], { type: 'application/zip' }))
        a.click()
        setTimeout(() => URL.revokeObjectURL(a.href), 30000)
      })
    },
  )
})
click('guide', () =>
  modal(
    'Measurement guide',
    '<p>Space plays or pauses. Left and right step by one source frame. Select an event in the log to move or delete it. Metric cards open their supporting interval. The cyan line shows smoothed cap speed and purple dots mark completed cycles.</p><p>Mark the start cue, water entry, first head emergence, turn onset, wall contact, push-off and finish. Use one consistent kick landmark. Freestyle and backstroke use left entry to left entry with one right entry. Butterfly uses paired hand entry. Breaststroke uses full forward extension.</p><p>Compare with independent measurements in Validation. Inferred 3D motion is for review only. No angles or roll are reported.</p>',
  ),
)
const startBroadcast = broadcast({ openRace, seek, showRange, post, work, toast, changeTab })
function followMode(on) {
  $('focusView').hidden = $('focusCap').hidden = $('focusFoot').hidden = !on
  $('stage').hidden = $('preset').closest('.cap').hidden = $('layers').parentElement.hidden = on
  $('showFocus').hidden = !!s.demo
}
click('showFocus', () => {
  followMode(true)
  paint()
})
click('show3d', () => {
  followMode(false)
  paint()
})
click('fullFocus', () =>
  document.fullscreenElement ? document.exitFullscreen() : $('replay').requestFullscreen(),
)
$('laneZoom').onchange = paint
function buildShots() {
  const el = $('shots')
  el.hidden = !!s.demo
  if (el.hidden) return
  const starts = [0, ...cuts(s.events).filter((k) => k > 0)]
  el.innerHTML =
    '<div class="group"><b id="shotTime"></b><button id="earlierShot" title="Previous camera shot">‹</button><select id="shotChoice" aria-label="Camera shots">' +
    starts
      .map(
        (k, n) =>
          '<option value="' +
          k +
          '">' +
          time(s.frames[k].t) +
          ' · ' +
          ((s.nationals && shotNames[boundaries.indexOf(k)]) || 'Camera ' + (n + 1)) +
          '</option>',
      )
      .join('') +
    '</select><button id="laterShot" title="Next camera shot">›</button></div>' +
    (s.nationals
      ? '<div class="group">' +
        [0, 1, 2, 3]
          .map(
            (k) =>
              '<button data-length="' +
              k +
              '">' +
              (k + 1) * 50 +
              ' m · ' +
              fmt(splits[k] - (splits[k - 1] || 0)) +
              '</button>',
          )
          .join('') +
        '</div>'
      : '') +
    '<div class="group"><button id="reviewGap">Next gap</button><button id="suggest">Find cap</button></div>'
  let choice = $('shotChoice')
  const breaks = identityBreaks(s)
  if (breaks.length) {
    const review = document.createElement('button')
    review.id = 'reviewStop'
    review.textContent = 'Check identity (' + breaks.length + ')'
    review.title = 'Jump to the next unresolved tracking stop. Wraps to the first stop.'
    review.onclick = () => {
      const target = breaks.find(stop => stop.frame > i) ?? breaks[0]
      seek(target.frame)
      toast(target.label + ' · Find the same swimmer in a clear frame and select the cap again.')
    }
    $('reviewGap').before(review)
  }
  choice.onchange = () => seek(+choice.value)
  click('earlierShot', () => seek(starts[Math.max(0, choice.selectedIndex - 1)]))
  click('laterShot', () => seek(starts[Math.min(starts.length - 1, choice.selectedIndex + 1)]))
  for (let b of el.querySelectorAll('[data-length]'))
    b.onclick = () => {
      let l = m.laps[+b.dataset.length]
      if (finite(l?.a) && finite(l?.b)) showRange(l.a, l.b)
      else toast('Restore the missing wall markers to review this interval.')
    }
  click('reviewGap', () => {
    let gap = s.frames.findIndex((f, k) => k > i && !f.head && s.frames[k - 1].head)
    if (gap < 0) return toast('No later transition from a cap match to a gap.')
    seek(gap)
  })
  click('suggest', () => {
    video.pause()
    const here = a => sameShot(a.f, i, cuts(s.events))
    let anchor = s.anchors.filter(here).sort((a, b) => Math.abs(a.f - i) - Math.abs(b.f - i))[0]
    if (!anchor && s.nationals) {
      let f = s.events
        .filter((e) => e.type === 'Cap apex' && e.xy && here(e))
        .sort((a, b) => Math.abs(a.f - i) - Math.abs(b.f - i))[0]
      if (f)
        anchor = {
          f: f.f,
          head: [f.xy[0] / 640, f.xy[1] / 360],
          radius: s.frames[f.f].radius ?? 0.015,
        }
    }
    if (!anchor) return toast('Select the swimmer’s cap in this camera shot before searching for matches.')
    let frame = i
    work('Comparing cap appearance…', async () => {
      let choices = await post('suggest', { key: s.key, f: frame, anchor })
      if (i !== frame) return
      const stop = breaks.find(stop => stop.frame === frame && sameShot(stop.last, frame, cuts(s.events)))
      if (stop?.candidate) {
        const hint = stop.candidate
        choices = [{...hint, motion:true}, ...choices.filter(c =>
          Math.hypot(c.head[0]-hint.head[0], (c.head[1]-hint.head[1])*video.videoHeight/video.videoWidth)
            > Math.max(c.radius,hint.radius))].slice(0,3)
      }
      if (!choices.length) return toast('No close match. Click the cap directly.')
      let box = $('calibration')
      box.hidden = false
      box.innerHTML =
        '<p data-candidates>Possible matches for the cap in frame ' +
        anchor.f +
        '. Confirm the lane before choosing. These are visual similarities only.</p><div class="group"></div>'
      for (let [n, c] of choices.entries()) {
        let btn = document.createElement('button')
        btn.textContent = 'Candidate ' + (n + 1) + (c.motion ? ' · motion cue, verify' : ' · similarity ' + fmt(c.score, 2))
        btn.onclick = () => {
          startPick(c.head)
          sel.radius = c.radius
          $('trackForm').elements.radius.value = fmt(c.radius * 100, 1)
          paint()
        }
        box.lastElementChild.append(btn)
        $('overlay').insertAdjacentHTML(
          'beforeend',
          '<g transform="translate(' +
            c.head[0] * 1000 +
            ' ' +
            (c.head[1] * 1000 * video.videoHeight) / video.videoWidth +
            ')"><circle r="26" stroke="#ffc776" stroke-width="4" fill="none"/><text y="-29" fill="white" font-size="25">' +
            (n + 1) +
            '</text></g>',
        )
      }
      let close = document.createElement('button')
      close.textContent = 'Dismiss'
      close.onclick = cancelPick
      box.lastElementChild.append(close)
    })
  })
}
demo()
import { mountTests } from './nationals-tests.js'
const available = startBroadcast()
const localFinals = mountTests(available,openRace,()=>{
  $('division').value='F'
  openRace(s.nationals ? s : savedNationals ?? originalBroadcast(),261)
}, () => startBroadcast(true))
const reviewFilm = mountSearch(filmLibrary, available, seconds => {
  $('division').value = 'F'
  const data = s.nationals ? s : savedNationals ?? originalBroadcast()
  openRace(data, seconds ? Math.min(seconds*30, data.frames.length-1) : 261)
}, (person,race,info) => {
  const session = s.filmId === race.id ? {data:s,frame:i} : filmSessions.get(race.id)
  if (session) {
    session.data.athlete = person.name
    openRace(session.data,session.frame)
    return
  }
  if(race.kept) {
    return work('Opening saved analysis…',async()=>{
      const saved=await restoreFilm(race.id,indexVideo)
      if(!saved)throw Error('The saved video is missing from browser storage.')
      saved.data.athlete=person.name
      openRace(saved.data,saved.frame)
    })
  }
  changeTab('online')
  disposePlayer = linkedReview(filmLibrary, person,race,info, () => changeTab('workspace'), () => {
    changeTab('workspace')
    settings(true,{person,race,division:info.event?.split('-')[1]})
    if (info.lane != null) dialog.querySelector('[name=lane]').value = info.lane
    if (info.event) {
      const [,,distance,stroke] = info.event.split('-')
      const preset = (name,label) => {
        const select = dialog.querySelector('[name='+name+']')
        const option = [...select.options].find(o=>o.textContent.toLowerCase() === label.toLowerCase())
        if (option) select.value=option.value
      }
      preset('course',info.course+' m')
      preset('stroke',stroke)
      dialog.querySelector('[name=race]').value=distance
    }
  }, { post, openRace, toast })
}, localFinals)
if (location.hash === '#films') changeTab('broadcast')
watch()
document.addEventListener('click', (e) => {
  let a = e.target.closest(
    '[data-range],[data-seek],[data-edit],[data-jump],[data-metric],[data-remove]',
  )?.dataset
  if (!a) return
  if (a.range) showRange(...a.range.split(',').map(Number))
  if (a.jump) {
    if (tab !== 'workspace') changeTab('workspace')
    seek(+a.jump)
  }
  if (a.edit) eventEditor(+a.edit)
  if (a.metric) metric(+a.metric)
  if (a.remove) {
    s.checks.splice(+a.remove, 1)
    changeTab(tab)
  }
})
function reference() {
  let types = ['Official split', 'Entries', 'Breakout', 'Landmark']
  modal(
    'Independent reference',
    select('Reference', 'type', types) +
      field('Lap number (landmarks use source frame)', 'at', 1, 0, s.frames.length - 1) +
      field('Expected seconds, count, frame or distance', 'value', 0, 0, 1e6, 'any') +
      submit('Compare'),
    (d) => {
      const name=types[d.type]
      if(name!=='Landmark'&&(+d.at<1||+d.at>s.race/s.course)){alert('Choose a lap in this race.');return false}
      if((name==='Breakout'||name==='Entries')&&!Number.isInteger(+d.value) || name==='Breakout'&&+d.value>=s.frames.length){alert('Check the frame or count.');return false}
      if(s.checks.some(x=>x.type===name&&x.at===+d.at)){alert('Remove the existing reference for this location first.');return false}
      s.checks.push({ type:name, at:+d.at, value:+d.value })
      changeTab(tab)
    },
  )
}
function metric(k) {
  let v = m.samples[i],
    l = m.laps.find((l) => l.lap === v.lap),
    c = v.cycle,
    f = s.frames[i]
  let phase = m.segments.find((seg) => seg.lap === v.lap && seg.name === v.phase)
  const avg = v.direct ?? v.sector
  let r = [finite(v.speed) ? v : (avg ?? l), c, avg ?? c, { a: i, b: i }, phase ?? { a: i, b: i }][
    k
  ]
  let text = [
    finite(v.speed)
      ? 'Estimated slope of calibrated cap position over video time. Windows exclude template scores below 0.70, gaps and marked cuts. Match scores are not probabilities. Lowest score in this window ' +
        fmt(100 * v.q, 0) +
        '%.'
      : finite(l?.speed)
        ? 'Course length divided by the marked lap time. Instantaneous speed unavailable.'
        : 'Calibrate and track through a continuous window, or mark both ends of a lap.',
    s.apex
      ? 'Estimated cycles/min from successive visible cap peaks. Only peaks in the same shot count. No hand extension is inferred.'
      : '60 divided by the last complete surface cycle duration in seconds. Mark consecutive cycle boundaries and the opposite entry for alternating strokes.',
    'Difference of calibrated positions at those same cycle boundaries. Both positions must be in one tracked segment.',
    'Cap center projected along the lane axis. Requires two known distances bracketing the cap. Template match ' +
      fmt(f.score, 2) +
      '.',
    'Phase follows marked start, water entry, push-off, breakout, turn and finish events.',
  ][k]
  if (k === 0 && !finite(v.speed) && avg)
    text = v.sector
      ? '10 m divided by video time between two observed rope crossings in the same shot. The value is an interval average.'
      : 'Average speed between two cap peaks. Wall position is remeasured at each endpoint using the lane-rope scale.'
  if (k === 2 && v.sector)
    text =
      'Section speed × mean duration of overlapping cap cycles (frames ' +
      v.sector.cycleA +
      '–' +
      v.sector.cycleB +
      '). This proxy describes the section. Individual stroke distances are unavailable here.'
  if (k === 2 && (v.direct || (!v.sector && c?.method?.includes('wall / rope'))))
    text =
      'Estimated cap travel over one breath cycle. The overhead shot uses the 25 m midpoint scale. The finish uses the red 5 m zone. Head movement and perspective affect accuracy.'
  if (k === 3 && s.nationals)
    text = f.pool
      ? 'Estimated cumulative distance relative to the wall. The gold bracket shows the red 5 m zone, used to check the overhead 25 m scale and calibrate the finish.'
      : finite(v.markDistance)
        ? 'Cumulative distance at a reviewed lane-rope crossing.'
        : 'Distance is shown at calibrated observations and rope crossings only.'
  let interval = finite(r?.a) && finite(r?.b)
  modal(
    $('metrics').children[k].querySelector('label').textContent,
    '<p>' +
      text +
      '</p><p>' +
      (s.demo
        ? 'Synthetic fixture'
        : s.nationals
          ? 'TV clock, official splits and approximate cap observations'
          : k === 1 || k === 4
            ? 'User-marked events'
            : 'Calibrated tracking or event timing') +
      (interval
        ? ' · Frames ' +
          r.a +
          ' – ' +
          r.b +
          ' · ' +
          time(s.frames[r.a].t) +
          ' – ' +
          time(s.frames[r.b].t)
        : ' · Interval unavailable') +
      '</p>' +
      (interval ? submit('Show interval') : ''),
    () => showRange(r.a, r.b),
  )
}

click('raceAtlas', () => {
  try {
    const race=workspaceRace(s,m)
    const key=[race.course,$('division').value,race.distance,race.stroke].join('-')
    const distances={FREESTYLE:[50,100,200,400,800,1500],MEDLEY:[...(race.course==='SCM'?[100]:[]),200,400]}
    if(!(distances[race.stroke]||[50,100,200]).includes(race.distance))throw Error('No matching world ranking for this distance.')
    sessionStorage.setItem('sv-comparison',JSON.stringify(race))
    window.open('/atlas.html?race='+encodeURIComponent(key),'_blank')
  }catch(e){alert(e.message)}
})
