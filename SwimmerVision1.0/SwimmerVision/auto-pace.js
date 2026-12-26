import { capGuide } from './cropped-guide.js'

// The race clock can place a tick on a rail without any camera geometry.
// Only put a line in the water when we have a projection or a trusted cap.
export function autoPace(paint, pickCap) {
  const button = document.getElementById('autoPace')
  const label = document.getElementById('paceNow')
  const rail = document.getElementById('paceProgress')
  const canvas = document.createElement('canvas')
  canvas.className = 'autoLine'
  canvas.setAttribute('aria-hidden', 'true')
  const ctx = canvas.getContext('2d')
  const video = document.getElementById('video')
  let enabled = true
  let quick = false
  function configure(s, timed, picking) {
    quick = !!pickCap && !timed && !s.nationals && !s.demo && !s.anchors?.length && (!picking || picking.quick)
    const title = quick ? (picking ? 'Cancel' : 'Auto track') : 'Auto pace'
    if (button.textContent !== title) {
      button.textContent = title
      button.title = quick ? 'Tap the swimmer’s cap to follow this camera shot' : 'Show automatic pace on the video'
    }
    if (quick) button.removeAttribute('aria-pressed')
    else button.setAttribute('aria-pressed', String(enabled))
  }
  function set(on) {
    enabled = on
    button.setAttribute('aria-pressed', String(on))
  }
  button.onclick = () => {
    if (quick) {
      set(true)
      pickCap()
      return
    }
    set(!enabled)
    paint()
  }
  function clear() {
    label.hidden = rail.hidden = true
    canvas.remove()
  }
  function lineAt(line, height, frame, kind) {
    const {x, y, angle, half = 54} = line
    const h = Math.round(height * 1.5)
    if (canvas.width !== 1500 || canvas.height !== h) {
      canvas.width = 1500
      canvas.height = h
    }
    ctx.setTransform(1,0,0,1,0,0)
    ctx.clearRect(0,0,canvas.width,h)
    ctx.scale(1.5,1.5)
    ctx.translate(x,y)
    const theta = angle * Math.PI / 180
    ctx.rotate(theta)
    // Leave the cap visible, including when the lane midpoint isn't the cap.
    let a = 0, b = 0
    if (frame.head) {
      const dx = frame.head[0]*1000 - x, dy = frame.head[1]*height - y
      const r = Math.min(half*.54, Math.max(12,(frame.radius || .015)*1150))
      if (Math.abs(dx*Math.cos(theta) + dy*Math.sin(theta)) < r) {
        const center = dy*Math.cos(theta) - dx*Math.sin(theta)
        a = Math.max(-half,center-r)
        b = Math.min(half,center+r)
      }
    }
    ctx.beginPath()
    if (a > -half) { ctx.moveTo(0,-half); ctx.lineTo(0,Math.min(a,half)) }
    if (b < half) { ctx.moveTo(0,Math.max(b,-half)); ctx.lineTo(0,half) }
    ctx.lineCap = 'round'
    if (kind === 'split') ctx.setLineDash([10,10])
    ctx.lineWidth = 8
    ctx.strokeStyle = 'rgba(1,22,38,.68)'
    ctx.stroke()
    ctx.lineWidth = 4
    ctx.strokeStyle = '#68ffe1'
    ctx.stroke()
    ctx.setLineDash([])
    canvas.dataset.source = kind
    if (!canvas.isConnected) document.getElementById('overlay').before(canvas)
  }
  function draw(s, i, height, reading, references, project, inspecting) {
    if (!enabled) return clear()
    const frame = s.frames[i]
    const cap = capGuide(s,i,height)
    const tracked = ['cap','rope','demo'].includes(reading?.source)
    const onClock = !!reading && !tracked
    const mapped = reading && !inspecting && project(reading.distance)
    // When only split interpolation is available, prefer the actual cap.
    // A manually selected swimmer must not be replaced by a preset on loss.
    const useMap = mapped && (tracked || (!s.anchors?.length && (cap || !frame.head)))
    const line = inspecting ? null : useMap ? mapped : cap
    const kind = (line === cap && cap) || line?.relative ? 'cap' : onClock ? 'split' : 'scale'
    if (line && video.readyState >= 2 && !video.seeking) lineAt(line,height,frame,kind)
    else canvas.remove()
    rail.hidden = !reading
    if (reading) {
      rail.style.setProperty('--progress', 100*reading.distance/s.race+'%')
      for (let k=0;k<2;k++) {
        const tick = rail.children[k]
        tick.hidden = !references[k]
        if (references[k]) tick.style.left = 100*references[k].distance/s.race+'%'
      }
    }
    const speed = reading?.speed
    const text = reading ? (onClock && reading.source !== 'finished' ? '≈' : '') +
      reading.distance.toFixed(1) + ' m' +
      (Number.isFinite(speed) ? ' · ' + speed.toFixed(2) + ' m/s' + (onClock ? ' avg' : '') : '')
      : cap ? 'Cap position' : ''
    label.hidden = !text
    if (label.textContent !== text) label.textContent = text
    if (text) label.dataset.source = reading?.source ?? 'position'
    if (line) return kind
    return reading ? 'rail' : null
  }
  return { configure, draw, clear, set, get enabled() { return enabled } }
}
