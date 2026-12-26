import { multiTrack, cameraRequest, wallMap, startSide, buildWallMaps } from './pool-auto.js'
import { followCamera } from './camera-track.js'
import { shotBounds, laneFromSides, laneAt, validLane } from './lane-map.js'
import { poolCamera } from './pool-cameras.js'
import { pausedWall } from './frame-wall.js'

const el = (id) => document.getElementById(id)
export function laneEditor(paint, getFrame, changed) {
  const form = el('mapTools'),
    hint = el('mapHint')
  let race, draft
  const controls = ['mapA', 'mapB', 'mapFixed']
  let tracking
  const track = el('followCamera')
  el('followSwimmer').onclick = () => {
    stop()
    paint()
    el('select').click()
  }
  function busy(value) {
    for (const id of [
      ...controls,
      'undoMap',
      'applyMap',
      'followCamera',
      'removeMap',
      'findPool',
      'resetMapPoints',
      'poolSide',
    ])
      el(id).disabled = value
  }
  function stop() {
    tracking?.abort()
    tracking = null
    busy(false)
    draft = null
    form.hidden = true
    el('mapLane').setAttribute('aria-expanded', 'false')
    el('source').classList.remove('mappingLane')
  }
  function read() {
    draft.a = el('mapA').valueAsNumber
    draft.b = el('mapB').valueAsNumber
    draft.fixed = el('mapFixed').checked
  }
  function prompt() {
    const { a, b, points } = draft
    const ready = laneFromSides(draft, race.course)
    track.hidden = draft.fixed || !ready
    track.disabled = !ready
    el('applyMap').disabled = !ready
    const video = el('video')
    const ratio = Math.min(1, 800 / Math.max(video.videoWidth, video.videoHeight))
    const edge = points.some(
      ([x, y]) =>
        Math.min(Math.min(x, 1 - x) * video.videoWidth, Math.min(y, 1 - y) * video.videoHeight) * ratio < 14,
    )
    el('undoMap').hidden = !form.classList.contains('manual')
    el('undoMap').disabled = !points.length
    el('applyMap').hidden = !ready
    form.classList.toggle('mapReady', !!ready)
    hint.textContent = !form.classList.contains('manual') && !ready
      ? 'For pace lines, find a wall with four red rope ends. No scale needed to follow a swimmer.'
      : !(a >= 0 && a < b && b <= race.course)
      ? 'Enter two increasing distances from the starting end.'
      : [
          'Side 1 · Mark ' + a + ' m on a rope, or use Find pool.',
          'Side 1 · Place point 2 at ' + b + ' m on the same side.',
          'Side 2 · Place point 3 opposite point 1 at ' + a + ' m.',
          'Side 2 · Place point 4 opposite point 2 at ' + b + ' m.',
          ready
            ? draft.fixed
              ? 'Ready for this camera shot.'
              : edge
                ? 'A point is near the edge. Tracking can continue from the visible lane ropes if a corner leaves the picture. Apply saves a manual frame.'
                : 'Track up to 6 s each way, or Apply to save a manual frame. Tracking replaces overlapping maps.'
            : 'Mark two separate sides of the same lane. Undo and try again.',
        ][points.length]
  }
  function inShot(m) {
    return m.f >= draft.start && m.f < draft.end
  }
  function suggest(map, message) {
    form.classList.remove('manual')
    el('mapA').value = map.a
    el('mapB').value = map.b
    el('mapFixed').checked = false
    const [a, b, c, d] = map.points
    draft.points = [a, b, d, c]
    read()
    prompt()
    hint.textContent = message
    paint()
  }
  function savedScale() {
    const f = draft.f
    return [laneAt(race, f), startSide(race) === 'left' && poolCamera(race, f), buildWallMaps(race).get(f)]
      .find(m => m && !m.underwater && validLane(m, race.course))
  }
  el('mapLane').onclick = () => {
    if (draft) {
      stop()
      paint()
      return
    }
    if (document.querySelector('.views').dataset.mode === 'replay')
      document.querySelector('[data-mode=source]').click()
    el('paceStatus').textContent = ''
    el('video').pause()
    const f = getFrame(),
      [start, end] = shotBounds(race, f)
    const maps = (race.laneMaps || []).filter((m) => m.f >= start && m.f < end)
    const earlier = maps.at(-1)
    draft = { f, start, end, points: [] }
    el('mapA').value = earlier?.a ?? 0
    el('mapB').value = earlier?.b ?? race.course
    el('mapFixed').checked = earlier?.fixed ?? true
    el('followSwimmer').hidden = !!race.demo
    el('removeMap').hidden = !maps.length
    el('mapLane').setAttribute('aria-expanded', 'true')
    el('source').classList.add('mappingLane')
    form.hidden = false
    form.classList.remove('manual')
    read()
    prompt()
    const cached = savedScale()
    if (cached) suggest(cached, 'Existing scale · Check the rope marks, then track the camera.')
    else paint()
    form.scrollIntoView({ block: 'nearest' })
  }
  for (const id of controls)
    el(id).oninput = () => {
      read()
      prompt()
      paint()
    }
  el('undoMap').onclick = () => {
    draft.points.pop()
    prompt()
    paint()
  }
  el('resetMapPoints').onclick = () => {
    if (tracking) return
    form.classList.add('manual')
    draft.points = []
    prompt()
    paint()
  }
  el('cancelMap').onclick = () => {
    stop()
    paint()
  }
  el('removeMap').onclick = () => {
    race.laneMaps = race.laneMaps.filter((m) => !inShot(m))
    stop()
    changed()
    paint()
  }
  el('findPool').onclick = async () => {
    if (!draft || tracking) return
    const side = startSide(race)
    if (!side) {
      hint.textContent =
        'Choose Start on left or Start on right above for this angle. Use only with 5 m red rope sections.'
      return
    }
    const controller = (tracking = new AbortController())
    busy(true)
    hint.textContent = 'Checking the wall and red rope sections…'
    try {
      let observation, issue = ''
      try {
        const signal = AbortSignal.any && AbortSignal.timeout
          ? AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]) : controller.signal
        observation = await cameraRequest(race, draft.f, signal)
      } catch (error) {
        if (controller.signal.aborted) return
        issue = error.name === 'Error' ? error.message + ' ' : 'Local detector offline. '
      }
      if (controller.signal.aborted) return
      let map = wallMap(observation, race.course, side)
      if (!map) {
        const cached = savedScale()
        if (cached) {
          suggest(cached, 'Using the saved scale for this frame. Check both ropes before tracking.')
          return
        }
        try {
          observation = pausedWall(el('video'), race.frames[draft.f].t)
          map = wallMap(observation, race.course, side)
        } catch {
          // A blocked or undecoded frame does not establish a distance scale.
        }
      }
      if (!map) {
        hint.textContent =
          issue +
          'No reliable 5 m wall here. Follow the swimmer without a scale, or mark two distances on both ropes.'
        return
      }
      suggest(map, map.ropes + ' ropes · ' + observation.wall + ' wall. Check the 5 m transition before tracking.')
    } catch (err) {
      if (!controller.signal.aborted) hint.textContent = err.message
    } finally {
      if (tracking === controller) {
        tracking = null
        const message = hint.textContent
        busy(false)
        prompt()
        hint.textContent = message
      }
    }
  }
  track.onclick = async () => {
    const lane = draft && laneFromSides(draft, race.course)
    if (!lane || lane.fixed || tracking) return
    const controller = (tracking = new AbortController())
    busy(true)
    hint.textContent = 'Checking all four points...'
    try {
      let maps, stops
      try {
        hint.textContent = 'Tracking pool features across this shot…'
        const result = await multiTrack(race, lane, controller.signal)
        maps = result.tracked
        stops = result.stops
      } catch {
        if (controller.signal.aborted) return
        maps = await followCamera(race, lane, controller.signal, (n) => {
          hint.textContent = 'Following camera · ' + n + ' frames matched'
        })
      }
      if (controller.signal.aborted) return
      if (maps.length < 2) {
        hint.textContent =
          (stops?.find((x) => !x.startsWith('Shot')) || 'Could not follow the camera') +
          '. Mark both visible lane ropes or Apply to save a manual key.'
        return
      }
      const bridged = maps.filter((m) => m.gap >= 0).length
      const first = maps[0].f,
        last = maps.at(-1).f
      const keep = (race.laneMaps || []).filter(
        (m) => !inShot(m) || (!m.fixed && (m.f < first || m.f > last)),
      )
      race.laneMaps = [...keep, ...maps].sort((a, b) => a.f - b.f)
      el('showScale').checked = true
      stop()
      changed()
      paint()
      el('paceStatus').textContent =
        'Tracked frames ' +
        first +
        '–' +
        last +
        (bridged ? ' · ' + bridged + ' estimated matches' : '') +
        (stops?.find((x) => !x.startsWith('Shot')) ? ' · ' + stops.find((x) => !x.startsWith('Shot')) : '') +
        '. Check the scale against the ropes.'
    } catch (err) {
      if (!controller.signal.aborted)
        hint.textContent = 'Could not read the video. Apply to save a manual frame.'
    } finally {
      if (tracking === controller) {
        tracking = null
        busy(false)
      }
    }
  }
  form.onsubmit = (e) => {
    e.preventDefault()
    const lane = draft && laneFromSides(draft, race.course)
    if (!lane || tracking) return
    // A manual correction replaces the automatic run at this frame.
    // Unrelated runs in the same shot remain usable.
    const groups = new Map()
    for (const map of race.laneMaps || []) {
      if (!map.group || !inShot(map)) continue
      const run = groups.get(map.group) || { first: map.f }
      groups.set(map.group, { first: run.first, last: map.f })
    }
    const separate = (m) => {
      const run = groups.get(m.group)
      return run && (draft.f < run.first || draft.f > run.last)
    }
    const keep = (race.laneMaps || []).filter(
      (m) =>
        !inShot(m) ||
        (!draft.fixed &&
          !m.fixed &&
          (m.group ? separate(m) : draft.f !== m.f && m.a === draft.a && m.b === draft.b)),
    )
    if (form.closest('.missingTimes')) el('showScale').checked = true
    race.laneMaps = [...keep, lane].sort((a, b) => a.f - b.f)
    stop()
    changed()
    paint()
  }
  return {
    update(s) {
      race = s
      stop()
    },
    stop,
    pick(point) {
      if (!draft) return false
      if (tracking) return true
      if (!draft.points.length) form.classList.add('manual')
      if (draft.points.length < 4) draft.points.push(point)
      prompt()
      paint()
      return true
    },
    draw(frame, height, picking) {
      el('mapLane').disabled = !!picking
      if (!draft) return
      if (draft.f !== frame || picking || !el('video').paused) {
        stop()
        return
      }
      const p = draft.points.map(([x, y]) => [1000 * x, height * y])
      const lane = laneFromSides(draft, race.course)
      const fill = lane
        ? '<polygon points="' +
          lane.points.map(([x, y]) => [x * 1000, y * height].join(',')).join(' ') +
          '" fill="#64ffde" fill-opacity=".12"/>'
        : ''
      const color = (i) => (i < 2 ? '#64ffde' : '#ffce76')
      const side = (i) =>
        p[i + 1]
          ? '<line class="laneSide" x1="' +
            p[i][0] +
            '" y1="' +
            p[i][1] +
            '" x2="' +
            p[i + 1][0] +
            '" y2="' +
            p[i + 1][1] +
            '" stroke="' +
            color(i) +
            '" stroke-width="4"/>'
          : ''
      return (
        fill +
        side(0) +
        side(2) +
        p
          .map(
            ([x, y], i) =>
              '<g transform="translate(' +
              x +
              ' ' +
              y +
              ')"><circle r="16" fill="#142232" stroke="' +
              color(i) +
              '" stroke-width="3"/><text text-anchor="middle" y="6" font-size="17" fill="white">' +
              (i + 1) +
              '</text></g>',
          )
          .join('')
      )
    },
  }
}
