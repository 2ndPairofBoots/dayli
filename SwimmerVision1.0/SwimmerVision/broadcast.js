import {
  nationals,
  shotNames,
  boundaries,
  link,
  results,
  splits,
  reviewFrame,
} from './nationals.js'
import { libraryLink } from './film-links.js'
import { time, escape, fmt } from './reports.js'
import { focusCrop } from './review-motion.js'
const $ = (id) => document.getElementById(id)
const storageKey = 'SwimmerVision-UDf4fPLXZOQ-v1'
let saved = []
try {
  saved = JSON.parse(localStorage.getItem(storageKey)) || []
} catch {}
let fileKey, objectURL, live, cache
const replays = [
  [186, 198.8, 'Underwater · unconfirmed'],
  [199.5, 208.5, '150 m turn', 3340, 3556],
  [209.5, 218.5, 'Final length', 4086, 4320],
  [219.5, 226.5, 'Overhead · field'],
  [227.5, 235.5, 'Lane 4 finish'],
  [238, 242, 'Results board'],
]
export function broadcast({ openRace, seek, showRange, post, work, toast, changeTab }) {
  const el = $('broadcastTools')
  el.innerHTML = `
  <div id="meetGrid">
   <div class="panel desk">
    <div class="sectionHeading"><h2>Broadcast review</h2><a href="${link}" target="_blank" rel="noopener noreferrer">Watch on YouTube ↗</a></div>
    <video id="meetPlayer" preload="metadata" controls playsinline></video>
    <div class="group"><button id="inHere">Set in</button><label>In · seconds<input type="number" step="any" min="0" id="inTime" value="8.7"></label><button id="outHere">Set out</button><label>Out · seconds<input type="number" step="any" min="0" id="outTime" value="155.2"></label><button id="cue">Preview</button></div>
    <div class="group"><label>Clip name<input id="clipName" placeholder="e.g. 150 m turn"></label><button id="saveClip">Save clip</button><button id="makeClip" class="primary">Analyze interval</button></div>
    <p id="meetNote">Save review intervals without duplicating race events. Analyze interval opens a separate, unmarked clip. Export the current session before switching.</p>
    <div id="savedClips"></div>
    <div id="replays"><h3>Replay index</h3><p>Review these clips separately. Slow motion is excluded from race timing. Choose the matching live sequence to see lane 6 at race speed.</p></div>
    <details><summary>Use another local meet recording</summary><p>Only use footage you have permission to process. The file stays on this computer. One local temporary copy supports multiple excerpts.</p><input type="file" accept="video/*" id="meetFile"></details>
   </div>
   <div class="panel desk">
    <span class="mint">2026 TOYOTA NATIONALS · FINAL</span><h2>Maddy Huggins</h2><p>Lane 6 · 200 m breaststroke · 3rd place</p>
    <div class="group"><button class="primary" id="openNationals">Open lane 6 workspace</button>
    <a href="${libraryLink({athlete:'83d5ab49-797a-4ee6-a70c-998714757748', name:'Maddy Huggins', title:'2026 Nationals · 200 m breaststroke final', url:link+'&t=8s'})}">Save broadcast to profile</a></div>
    <div id="officialTable"></div>
    <a href="${results}" target="_blank" rel="noopener noreferrer">Official results ↗</a>
    <h3>Camera shots</h3><div id="jumpList"></div>
    <p>Race markers use a broadcast clock estimate. Review the 100 m overhead shot for the turn, pullout and visible kicks. The underwater start view has no confirmed target.</p>
    <button id="demoRace">Open synthetic demo</button>
   </div>
  </div>`
  const player = $('meetPlayer')
  const tools = $('localBroadcast')
  tools.addEventListener('toggle', () => {
    if (tools.open && live && !player.src) loadMeet()
  })
  $('replays').innerHTML += replays
    .map(
      ([a, b, title, f], n) =>
        '<div class="group"><button data-replay="' +
        n +
        '">' +
        time(a) +
        ' · ' +
        title +
        '</button>' +
        (f ? '<button data-live="' + n + '">Live · ' + time(f / 30) + ' ↗</button>' : '') +
        '</div>',
    )
    .join('')
  $('replays').onclick = (e) => {
    if (!live) return toast('The original recording is required for these links.')
    const { replay, live: match } = e.target.dataset
    if (replay != null) {
      loadMeet()
      const [a, b] = replays[replay]
      loadRange(a, b)
      player.play()
    } else if (match != null) {
      const [, , , a, b] = replays[match]
      $('openNationals').click()
      showRange(a, b)
    }
  }
  let stop = null
  const range = () => [Number($('inTime').value), Number($('outTime').value)]
  function loadRange(a, b) {
    $('inTime').value = a.toFixed(3)
    $('outTime').value = b.toFixed(3)
    player.pause()
    player.currentTime = a
    stop = b
  }
  function valid() {
    let [a, b] = range()
    if (!player.src || !(a >= 0 && a < b && b <= player.duration + 0.01)) {
      toast('Set a start and end inside the recording.')
      return false
    }
    return true
  }
  player.ontimeupdate = () => {
    if (stop != null && player.currentTime >= stop) {
      player.pause()
      stop = null
    }
  }
  $('cue').onclick = () => {
    if (valid()) {
      loadRange(...range())
      player.play()
    }
  }
  for (let p of ['in', 'out'])
    $(p + 'Here').onclick = () => {
      $(p + 'Time').value = player.currentTime.toFixed(3)
      stop = null
    }
  function list() {
    $('savedClips').innerHTML = saved
      .map(
        ([a, b, t], k) =>
          '<div class="group"><button data-clip="' +
          k +
          '">' +
          escape(t) +
          ' · ' +
          time(a) +
          ' – ' +
          time(b) +
          '</button><button data-drop="' +
          k +
          '">Remove</button></div>',
      )
      .join('')
    try {
      if (!objectURL) localStorage.setItem(storageKey, JSON.stringify(saved))
    } catch {}
  }
  list()
  $('saveClip').onclick = () => {
    if (!valid()) return
    saved.push([...range(), $('clipName').value.trim() || 'Clip ' + (saved.length + 1)])
    $('clipName').value = ''
    list()
  }
  $('savedClips').onclick = (e) => {
    let { clip, drop } = e.target.dataset
    if (clip != null) {
      loadRange(...saved[clip])
      $('clipName').value = saved[clip][2]
    }
    if (drop != null) {
      saved.splice(+drop, 1)
      list()
    }
  }
  $('meetFile').onchange = (e) => {
    let file = e.target.files[0]
    if (!file) return
    if (objectURL) URL.revokeObjectURL(objectURL)
    player.src = objectURL = URL.createObjectURL(file)
    fileKey = null
    stop = null
    saved = []
    list()
    $('inTime').value = 0
    $('outTime').value = 0
  }
  $('makeClip').onclick = () => {
    if (!valid()) return
    let [start, end] = range()
    if (end - start > 3600) {
      toast('Select at most one hour per analysis interval.')
      return
    }
    player.pause()
    work('Preparing selected frames locally…', async () => {
      if (!fileKey) {
        let response = await fetch('/api/recording', {
          method: 'POST',
          headers: { 'X-SwimmerVision': 'local' },
          body: $('meetFile').files[0],
        })
        let d = await response.json()
        if (!response.ok) throw Error(d.error)
        fileKey = d.key
      }
      let clip = await post('excerpt', { key: fileKey, start, end })
      openRace({
        ...clip,
        excerpt: true,
        course: 50,
        unit: 'm',
        race: objectURL ? 100 : 200,
        stroke: objectURL ? 'Freestyle' : 'Breaststroke',
        lane: objectURL ? null : 6,
        anchors: [],
        checks: [],
        events: clip.cuts.map((f) => ({ f, type: 'Cut', source: 'Auto · review' })),
      })
      toast('Check course and swimmer settings with the gear, then choose the cap.')
    })
  }
  function loadMeet() {
    if (objectURL) {
      URL.revokeObjectURL(objectURL)
      objectURL = null
      saved = JSON.parse(localStorage.getItem(storageKey) || '[]')
      list()
    }
    fileKey = 'nationals'
    if (!player.src.endsWith('/media/nationals')) player.src = '/media/nationals'
  }
  $('officialTable').innerHTML =
    '<table><thead><tr><th>Mark</th><th>Length</th><th>Official</th></tr></thead><tbody>' +
    splits
      .map(
        (t, k) =>
          '<tr data-wall="' +
          k +
          '"><td>' +
          50 * (k + 1) +
          ' m</td><td>' +
          fmt(t - (splits[k - 1] || 0)) +
          ' s</td><td>' +
          time(t) +
          '</td></tr>',
      )
      .join('') +
    '</tbody></table>'
  $('jumpList').innerHTML = shotNames
    .map(
      (name, k) =>
        '<button data-shot="' + k + '">' + time(boundaries[k] / 30) + ' · ' + name + '</button>',
    )
    .join('')
  el.addEventListener('click', (e) => {
    let action = e.target.closest('[data-wall],[data-shot]')?.dataset
    if (!action) return
    if (!live)
      return toast('Local recording unavailable. Use the YouTube link or select a local copy.')
    loadMeet()
    let { wall, shot } = action
    if (wall != null) loadRange(8.7 + splits[wall] - 5, 8.7 + splits[wall] + 3)
    else loadRange(boundaries[shot] / 30, boundaries[+shot + 1] / 30)
  })
  function openNationals(frame = 4047) {
    if (live) {
      loadMeet()
      openRace((cache ??= nationals()), frame)
    } else toast('Use the original race file on this computer to open the tracked workspace.')
  }
  $('openNationals').onclick = () => openNationals()
  $('demoRace').onclick = () => location.assign('/?demo')
  const meetInstructions = $('meetNote').textContent
  return async (rechecking = false) => {
    try {
      const response = await fetch('/api/nationals', {cache:'no-store',signal:AbortSignal.timeout(15000)})
      live = response.ok && (await response.json()).available === true
    } catch {
      live = false
    }
    if (!live) {
      $('meetNote').textContent =
        'No local recording is linked. Choose a file below to browse it. YouTube playback opens externally.'
      return false
    }
    $('meetNote').textContent = meetInstructions
    // Retry must never replace the coach's active analysis.
    if (rechecking) return true
    if (location.hash === '#films') {
      if (tools.open && !player.src) loadMeet()
      return true
    }
    if (!new URLSearchParams(location.search).has('demo'))
      openNationals(reviewFrame(location.search))
    else loadMeet()
    return true
  }
}

export function renderFocus(video, f, layers) {
  let canvas = $('focusView'),
    ctx = canvas.getContext('2d')
  if (video.readyState < 2 || !video.videoWidth || !video.videoHeight || video.seeking) {
    ctx.clearRect(0, 0, canvas.width, canvas.height)
    $('focusState').textContent = video.seeking && (f.head || f.focus) ? 'Seeking…' : 'Frame unavailable'
    return
  }
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const crop = focusCrop(f, $('laneZoom').value, reduce)
  const x = crop.x * video.videoWidth, y = crop.y * video.videoHeight
  const w = crop.span * video.videoWidth, h = crop.span * video.videoHeight
  // Use the source ratio even for portrait footage and the full-screen view.
  const scale = 960 / Math.max(video.videoWidth, video.videoHeight)
  const width = Math.round(scale * video.videoWidth), height = Math.round(scale * video.videoHeight)
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width
    canvas.height = height
  }
  ctx.drawImage(video, x, y, w, h, 0, 0, canvas.width, canvas.height)
  // Use the exact crop applied to the source so lane follow cannot drift.
  for (const layer of layers) {
    const sx = layer.width / video.videoWidth, sy = layer.height / video.videoHeight
    ctx.drawImage(layer, x*sx, y*sy, w*sx, h*sy, 0, 0, canvas.width, canvas.height)
  }
  const label = !f.head && !f.focus ? 'Position unavailable'
    : (f.origin === 'Template match' || f.origin === 'Local match') && !(f.score >= 0.65) ? 'Weak cap match'
    : reduce ? 'Reduced motion'
    : crop.mode === 'pose' ? 'Body estimate'
    : !f.head ? 'Estimated lane area'
    : f.origin === 'Reviewed cap' ? 'Reviewed cap'
    : f.origin === 'Manual' ? 'Manual cap'
    : f.origin === 'Local match' ? 'Local cap match'
    : 'Cap match'
  $('focusState').textContent = label + (crop.mode === 'wide' ? ' · wide' : ' · ' + fmt(1 / crop.span, 1) + '×')
}
