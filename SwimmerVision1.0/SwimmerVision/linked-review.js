import { filmUrls, parseFilmLink } from './film-links.js'
import { keepFilm, removeFilm } from './local-films.js'

let api
function loadPlayer() {
  if (window.YT?.Player) return Promise.resolve(window.YT)
  return (api ??= new Promise((resolve, reject) => {
    const script = document.createElement('script')
    window.onYouTubeIframeAPIReady = () => resolve(window.YT)
    script.src = 'https://www.youtube.com/iframe_api'
    script.onerror = () => {
      api = null
      reject(Error('Player API unavailable'))
    }
    document.head.append(script)
  }))
}

export function setCheckpoint(marks, distance, value) {
  const next = { ...marks }
  if (value === '') delete next[distance]
  else {
    const t = Number(value)
    if (
      !Number.isFinite(t) ||
      t < 0 ||
      Object.entries(marks).some(([d, v]) => +d !== distance && (distance - d) * (t - v) <= 0)
    )
      throw Error('Times must increase with distance. Clear any incorrect mark first.')
    next[distance] = t
  }
  return next
}

const node = (tag, text) => Object.assign(document.createElement(tag), { textContent: text })
const $ = (id) => document.getElementById(id)

function setupImport(library, person, race, info, { post, openRace, toast }) {
  const form = $('linkedImport')
  const fields = form.elements
  const status = $('importStatus')
  const { id, start } = parseFilmLink(race.url)
  const [, division, distance, stroke] = info.event?.split('-') ?? []
  fields.start.value = start
  fields.course.value = info.course || race.timing?.course || 50
  fields.distance.value = distance || race.timing?.finish || 100
  fields.lane.value = info.lane ?? ''
  fields.duration.value = Math.min(600, Math.round(+fields.distance.value * 0.9 + 30))
  const option = [...fields.stroke.options].find((o) => o.value.toUpperCase() === stroke)
  if (option) fields.stroke.value = option.value

  form.onsubmit = async (event) => {
    event.preventDefault()
    if (fields.analyze.disabled || !fields.permission.checked) return
    const course = +fields.course.value
    const length = fields.distance.valueAsNumber
    if (length % course) {
      status.textContent = 'Choose a race distance that uses whole pool lengths.'
      return
    }
    const request = {
      videoId: id, start: fields.start.valueAsNumber, duration: fields.duration.valueAsNumber,
      permission: fields.permission.checked,
    }
    const data = {
      filmId: race.id, athlete: person.name, division, course, unit: 'm', race: length,
      stroke: fields.stroke.value, lane: fields.lane.value === '' ? null : fields.lane.valueAsNumber,
      anchors: [], checks: [], offset: 0,
    }
    const keep = fields.keep.checked
    fields.analyze.disabled = true
    status.textContent = 'Fetching the clip and indexing frames locally. This can take a few minutes.'
    try {
      const clip = await post('youtube', request)
      if (!form.isConnected) return
      Object.assign(data, clip, {
        events: clip.cuts.map((f) => ({ f, type: 'Cut', source: 'Auto · review' })),
      })
      let message = 'Select the swimmer’s cap to track this angle. Analyze reopens this clip in this tab.'
      if (keep) {
        try {
          const media = await fetch(clip.url)
          if (!media.ok) throw Error('The indexed video is unavailable.')
          const file = await media.blob()
          if (!form.isConnected) return
          await keepFilm(race.id, { ...data, kept: true }, file)
          try {
            // Manual marks may have been edited while the request was running.
            const current = library.people().find((p) => p.id === person.id)?.races.find((r) => r.id === race.id)
            if (!current) throw Error('The linked race was removed.')
            library.keep(person.name, current)
          } catch (error) {
            await removeFilm(race.id)
            throw error
          }
          data.kept = true
          message = 'Clip saved in Film library. Select the swimmer’s cap to track this angle.'
        } catch (error) {
          message = 'Opened for this session only. ' + error.message
        }
      }
      if (!form.isConnected) return
      openRace(data)
      toast(message)
    } catch (error) {
      status.textContent = error.message || 'Import failed. Use local footage or manual splits.'
    } finally {
      fields.analyze.disabled = false
    }
  }
}

export function linkedReview(library, person, race, info, back, local, analysis) {
  const root = $('onlineReview')
  let controller
  const urls = filmUrls(race.url)
  let timing = race.timing || { course: info.course || 50, marks: {} }
  let lap = 0,
    player
  root.innerHTML = `
    <div class="filmsLabel"><h1></h1><button id="exitFilm">Back to local race</button></div>
    <p id="linkedTitle"></p>
    <div class="linkedLayout">
      <div><iframe allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>
        <p><a target="_blank" rel="noopener">Open on YouTube</a></p>
        <h2>Analyze a clip</h2>
        <p>Choose up to 10 minutes of race footage (256 MiB max). Use an uninterrupted view at race speed.</p>
        <form id="linkedImport">
          <div class="group">
            <label>Start (video seconds)<input name="start" type="number" min="0" max="86400" step="any" required></label>
            <button id="useFilmTime" type="button" disabled>Use player time</button>
            <label>Duration (seconds)<input name="duration" type="number" min="1" max="600" step="any" required></label>
          </div>
          <div class="group">
            <label>Course<select name="course"><option value="50">50 m</option><option value="25">25 m</option></select></label>
            <label>Race (m)<input name="distance" type="number" min="25" max="10000" step="25" required></label>
            <label>Stroke<select name="stroke"><option>Freestyle</option><option>Backstroke</option><option>Breaststroke</option><option>Butterfly</option><option>Medley</option></select></label>
            <label>Lane (optional)<input name="lane" type="number" min="0" max="99"></label>
          </div>
          <label class="check"><input type="checkbox" name="permission" required>I have permission from YouTube and the rights holder to download and analyze this clip.</label>
          <label class="check"><input type="checkbox" name="keep">Keep the clip and analysis in this browser after this session.</label>
          <div class="group">
            <button class="primary" name="analyze" type="submit">Analyze YouTube clip</button>
            <button type="button" id="linkedLocal">Import local footage</button>
          </div>
        </form>
        <p role="status" id="importStatus"></p>
      </div>
      <div>
        <div class="filmsLabel"><h2>Manual splits</h2><select aria-label="Pool length" id="filmCourse"><option value="50">50 m pool</option><option value="25">25 m pool</option></select></div>
        <p>Pause and mark the player time, or enter video seconds. Use live footage at race speed throughout. Replays and edits distort splits.</p>
        <div class="filmsLabel"><button id="prevLength">Previous</button><strong id="filmLength"></strong><button id="nextLength">Next</button></div>
        <div id="filmMarks"></div>
        <button id="filmFinish"></button>
        <p role="status" id="markStatus"></p>
        <label id="compareLabel" hidden>Compare splits with <select id="linkedCompare"></select></label>
        <div id="linkedSplits"></div>
      </div>
    </div>`
  root.hidden = false
  root.querySelector('h1').textContent = person.name + (info.lane != null ? ' · Lane ' + info.lane : '')
  $('linkedTitle').textContent = race.title + (info.lane != null ? ' · Indexed final' : ' · Unverified swimmer')
  $('exitFilm').onclick = back
  $('linkedLocal').onclick = local
  setupImport(library, person, race, info, analysis)
  $('useFilmTime').onclick = () => {
    player.pauseVideo()
    $('linkedImport').elements.start.value = player.getCurrentTime().toFixed(2)
  }
  root.querySelector('a').href = urls.watch
  const frame = root.querySelector('iframe')
  frame.title = race.title + ' on YouTube'
  frame.src = urls.embed + '&enablejsapi=1&origin=' + encodeURIComponent(location.origin)
  const status = $('markStatus')
  const compare = $('linkedCompare')
  function save(next) {
    library.saveTiming(person.id, race.id, next)
    timing = next
    status.textContent = 'Saved to this profile in your browser.'
  }
  function render() {
    const { course, marks } = timing
    $('useFilmTime').disabled = !player
    const start = course * lap
    const points = course === 50 ? [0, 5, 15, 25, 35, 45, 50] : [0, 5, 15, 25]
    $('filmLength').textContent = 'Length ' + (lap + 1) + ' · ' + start + '–' + (start + course) + ' m'
    $('prevLength').disabled = !lap
    $('filmCourse').value = course
    const entries = $('filmMarks')
    entries.replaceChildren()
    points.forEach((d) => {
      const at = start + d
      const row = node('div', ''),
        input = document.createElement('input')
      input.type = 'number'
      input.step = 'any'
      input.min = '0'
      input.value = marks[at] ?? ''
      input.placeholder = 'seconds'
      input.setAttribute('aria-label', at + ' m video seconds')
      const cue = node('button', 'Mark')
      const jump = node('button', 'Go')
      const change = (value) => {
        try {
          const next = setCheckpoint(timing.marks, at, value)
          const finish = timing.finish
          save({
            course,
            marks: next,
            finish: next[finish] && next[0] != null && at <= finish ? finish : undefined,
          })
          finishLabel()
          input.value = value
          jump.disabled = value === ''
          splits()
        } catch (e) {
          status.textContent = e.message
          input.value = timing.marks[at] ?? ''
        }
      }
      input.onchange = () => change(input.value)
      cue.disabled = !player
      cue.onclick = () => {
        player.pauseVideo()
        change(player.getCurrentTime().toFixed(2))
      }
      jump.disabled = marks[at] == null
      jump.onclick = () => {
        if (player) player.seekTo(timing.marks[at], true)
        else
          frame.src =
            urls.embed.split('&start=')[0] +
            '&enablejsapi=1&origin=' +
            encodeURIComponent(location.origin) +
            '&start=' +
            Math.floor(timing.marks[at])
      }
      row.append(node('span', at ? at + ' m' : 'Start'), input, cue, jump)
      entries.append(row)
    })
    const finish = $('filmFinish')
    function finishLabel() {
      finish.disabled =
        timing.marks[0] == null ||
        timing.marks[start + course] == null ||
        Object.keys(timing.marks).some((d) => +d > start + course)
      finish.textContent =
        timing.finish === start + course
          ? 'Remove ' + timing.finish + ' m pace reference'
          : 'Use ' + (start + course) + ' m finish for Pace lines'
      finish.title =
        'Mark the start and final touch to compare on local footage of the same distance and pool length.'
    }
    finishLabel()
    finish.onclick = () => {
      try {
        const distance = timing.finish === start + course ? undefined : start + course
        save({ ...timing, finish: distance })
        finishLabel()
        if (distance)
          status.textContent =
            'Available under Pace lines on local ' + distance + ' m races in a ' + course + ' m pool.'
      } catch (e) {
        status.textContent = e.message
      }
    }
    const refs = library
      .people()
      .flatMap((p) =>
        p.races
          .filter((r) => r.id !== race.id && r.timing?.course === course)
          .map((r) => ({ label: p.name + ' · ' + r.title, ...r })),
      )
    const prev = compare.value
    compare.replaceChildren(new Option('Off', ''), ...refs.map((r) => new Option(r.label, r.id)))
    compare.value = refs.some((r) => r.id === prev) ? prev : ''
    $('compareLabel').hidden = !refs.length
    function splits() {
      const box = $('linkedSplits')
      const ref = refs.find((r) => r.id === compare.value)?.timing.marks
      box.replaceChildren()
      const intervals =
        course === 50
          ? [
              [0, 15],
              [15, 25],
              [25, 35],
              [35, 45],
              [45, 50],
              [0, 50],
            ]
          : [
              [0, 15],
              [15, 25],
              [0, 25],
            ]
      for (const [a, b] of intervals) {
        const t = timing.marks[start + b] - timing.marks[start + a]
        if (!(t > 0)) continue
        const diff = t - (ref?.[start + b] - ref?.[start + a])
        const row = node('div', '')
        row.append(
          node('span', a + '–' + b + ' m'),
          node('strong', t.toFixed(2) + ' s'),
          node('span', ((b - a) / t).toFixed(2) + ' m/s'),
        )
        if (Number.isFinite(diff)) row.append(node('span', (diff > 0 ? '+' : '') + diff.toFixed(2) + ' s'))
        box.append(row)
      }
      if (!box.childElementCount) box.textContent = 'Mark both ends of a section to see time and speed.'
    }
    compare.onchange = splits
    splits()
  }
  $('filmCourse').onchange = (e) => {
    try {
      if (
        Object.keys(timing.marks).length &&
        !confirm('Changing the pool length clears saved marks for this race.')
      ) {
        e.target.value = timing.course
        return
      }
      save({ course: +e.target.value, marks: {} })
      lap = 0
      render()
    } catch (err) {
      status.textContent = err.message
      e.target.value = timing.course
    }
  }
  $('prevLength').onclick = () => {
    lap--
    render()
  }
  $('nextLength').onclick = () => {
    lap++
    render()
  }
  render()
  const fallback = () => {
    status.textContent = 'Player controls unavailable. Use the YouTube link and enter video seconds.'
  }
  loadPlayer()
    .then((YT) => {
      if (!frame.isConnected) return
      controller = new YT.Player(frame, {
        events: {
          onReady: (e) => {
            if (frame.isConnected) {
              player = e.target
              render()
            }
          },
          onError: () => {
            if (frame.isConnected) {
              player = null
              render()
              fallback()
            }
          },
        },
      })
    })
    .catch(fallback)
  return () => controller?.destroy?.()
}
