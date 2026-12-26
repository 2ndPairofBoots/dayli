import { validLane } from './lane-map.js'

// Match a small neighborhood of each reference point in both directions.
// One channel combines brightness with red/blue contrast at rope transitions.
export function cameraPixels({ data, width, height }) {
  const pixels = new Int16Array(width * height)
  for (let i = 0; i < pixels.length; i++) {
    const k = i * 4
    pixels[i] = (data[k] * 5 + data[k + 1] - 3 * data[k + 2]) >> 2
  }
  return { pixels, width, height }
}

const radius = 13
function patch(image, x, y) {
  const { pixels, width, height } = image
  if (x < radius || x >= width - radius || y < radius || y >= height - radius) return
  let sum = 0,
    square = 0
  const values = []
  for (let j = -radius; j <= radius; j += 2) {
    for (let k = -radius; k <= radius; k += 2) {
      const n = pixels[(y + j) * width + x + k]
      sum += n
      square += n * n
      values.push(n)
    }
  }
  const mean = sum / values.length
  const scale = Math.sqrt(square - sum * mean)
  if (!(scale > 7 * Math.sqrt(values.length))) return
  return values.map((n) => (n - mean) / scale)
}

function score(image, pattern, x, y) {
  const { pixels, width, height } = image
  if (x < radius || x >= width - radius || y < radius || y >= height - radius) return -1
  let sum = 0,
    sq = 0,
    dot = 0,
    i = 0
  for (let row = y - radius; row <= y + radius; row += 2) {
    for (let col = x - radius; col <= x + radius; col += 2) {
      const n = pixels[row * width + col]
      dot += pattern[i++] * n
      sum += n
      sq += n * n
    }
  }
  const energy = sq - (sum * sum) / i
  return energy > 36 * i ? dot / Math.sqrt(energy) : -1
}

function locate(image, pattern, x, y, range) {
  let best = -1,
    bx = x,
    by = y
  const stride = range * 2 + 1
  const scores = new Float32Array(stride * stride)
  let index = 0
  for (let j = y - range; j <= y + range; j++)
    for (let k = x - range; k <= x + range; k++) {
      const q = score(image, pattern, k, j)
      scores[index++] = q
      if (q > best) {
        best = q
        bx = k
        by = j
      }
    }
  if (best < 0.72 || Math.abs(bx - x) === range || Math.abs(by - y) === range) return
  index = 0
  for (let j = y - range; j <= y + range; j++)
    for (let k = x - range; k <= x + range; k++) {
      const q = scores[index++]
      if (q > best - 0.035 && (bx - k) ** 2 + (by - j) ** 2 > 16) return
    }
  return [bx, by, best]
}

// A direct observation must match in both directions and still look
// like the seed. After spray, the previous patch may itself be obscured.
function observe(prev, next, points, initial, seeds, i, previousGap) {
  const { width: w, height: h } = prev
  if (previousGap === i) {
    const [sx, sy] = seeds[i]
    const ref = patch(initial, Math.round(sx * w), Math.round(sy * h))
    if (!ref) return
    const x = Math.round(points[i][0] * w),
      y = Math.round(points[i][1] * h)
    const found = locate(next, ref, x, y, 12)
    if (!found || found[2] < 0.8) return
    const back = patch(next, found[0], found[1])
    const reverse = back && locate(initial, back, Math.round(sx * w), Math.round(sy * h), 8)
    if (!reverse || Math.hypot(reverse[0] - sx * w, reverse[1] - sy * h) > 2) return
    return { dx: found[0] - x, dy: found[1] - y, confidence: found[2] }
  }
  const [x, y] = points[i]
  const a = Math.round(x * w),
    b = Math.round(y * h)
  const pattern = patch(prev, a, b)
  if (!pattern) return
  const match = locate(next, pattern, a, b, 16)
  if (!match) return
  const [u, v, confidence] = match
  const back = patch(next, u, v)
  if (!back) return
  const reverse = locate(prev, back, u, v, 16)
  if (!reverse || Math.hypot(reverse[0] - a, reverse[1] - b) > 1.5) return
  // Re-centre against the original landmark to avoid accumulating
  // small integer offsets as the camera drifts by fractions of a pixel.
  const original = patch(initial, Math.round(seeds[i][0] * w), Math.round(seeds[i][1] * h))
  if (!original) return
  let cx = u,
    cy = v,
    best = 0.55
  for (let r = v - 2; r <= v + 2; r++)
    for (let c = u - 2; c <= u + 2; c++) {
      const q = score(next, original, c, r)
      if (q > best) {
        best = q
        cx = c
        cy = r
      }
    }
  if (best === 0.55) return
  return { dx: cx - a, dy: cy - b, confidence: Math.min(confidence, reverse[2]) }
}

// If foam spoils a corner, look around it for two independent, stable
// patches that agree on local motion. Each support must also match back
// to the seed image. Bound the search to the immediate neighbourhood.
function nearby(next, point, initial, seed) {
  const { width: w, height: h } = next
  const matches = []
  for (const [dx, dy] of [
    [0, -23],
    [0, 23],
    [-23, 0],
    [23, 0],
    [-21, -21],
    [21, 21],
    [-21, 21],
    [21, -21],
  ]) {
    const adjacent = [point[0] + dx / w, point[1] + dy / h]
    const source = [seed[0] + dx / w, seed[1] + dy / h]
    const m = observe(initial, next, [adjacent], initial, [source], 0, 0)
    if (!m) continue
    const peer = matches.find((a) => Math.hypot(a.dx - m.dx, a.dy - m.dy) <= 1.5)
    if (peer)
      return {
        dx: (peer.dx + m.dx) / 2,
        dy: (peer.dy + m.dy) / 2,
        confidence: Math.min(m.confidence, peer.confidence),
        support: true,
      }
    matches.push(m)
  }
}

export function followCorners(prev, next, points, initial = prev, seeds = points, recovery = null) {
  const { width: w, height: h } = prev
  if (w !== next.width || h !== next.height) return
  const deltas = points.map((_, i) => observe(prev, next, points, initial, seeds, i, recovery?.gap))
  if (recovery && w >= 320) {
    for (let i = 0; i < 4; i++) if (!deltas[i]) deltas[i] = nearby(next, points[i], initial, seeds[i])
  }
  const known = deltas.filter(Boolean)
  const gap = deltas.findIndex((d) => !d)
  if (gap !== -1) {
    // Infer one missing corner only in a near-translation. Never continue
    // from two points, switch the missing corner, or roll past a deadline.
    if (!recovery || known.length !== 3 || recovery.expired || (recovery.gap >= 0 && recovery.gap !== gap))
      return
    const median = (axis) => known.map((d) => d[axis]).sort((a, b) => a - b)[1]
    const dx = median('dx'),
      dy = median('dy')
    if (known.some((d) => d.confidence < 0.78 || Math.hypot(d.dx - dx, d.dy - dy) > 2.25)) return
    deltas[gap] = { dx, dy }
  }
  const minimum = Math.min(...known.map((d) => d.confidence))
  const result = points.map(([x, y], i) => [x + deltas[i].dx / w, y + deltas[i].dy / h])
  // Reject collapses, swaps or abrupt perspective changes in a short step.
  for (let i = 0; i < 4; i++)
    for (let j = i + 1; j < 4; j++) {
      const vector = (p) => [(p[i][0] - p[j][0]) * w, (p[i][1] - p[j][1]) * h]
      const [ax, ay] = vector(points),
        [bx, by] = vector(result)
      if (Math.hypot(ax - bx, ay - by) > Math.max(3, 0.09 * Math.hypot(ax, ay))) return
    }
  return { points: result, match: minimum, gap, support: known.some((d) => d.support) }
}

function wait(video, event, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(signal.reason)
    const finish = () => {
      signal.removeEventListener('abort', fail)
      clearTimeout(timeout)
      video['on' + event] = video.onerror = null
    }
    const fail = () => {
      finish()
      reject(Error('Camera tracking stopped. Check the local video.'))
    }
    const timeout = setTimeout(fail, 5000)
    signal.addEventListener('abort', fail, { once: true })
    video['on' + event] = () => {
      finish()
      resolve()
    }
    video.onerror = fail
  })
}

// Decode in a separate, silent player so the review frame never moves.
export async function followCamera(s, seed, signal, onProgress) {
  const video = document.createElement('video')
  video.muted = true
  const canvas = document.createElement('canvas')
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  async function read(i) {
    const ready = wait(video, 'seeked', signal)
    video.currentTime = s.frames[i].t + 0.0001
    await ready
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height)
    return cameraPixels(ctx.getImageData(0, 0, canvas.width, canvas.height))
  }
  try {
    const ready = wait(video, 'loadedmetadata', signal)
    video.src = s.url
    await ready
    const ratio = Math.min(1, 800 / Math.max(video.videoWidth, video.videoHeight))
    canvas.width = Math.round(video.videoWidth * ratio)
    canvas.height = Math.round(video.videoHeight * ratio)
    const initial = await read(seed.f)
    const group = crypto.randomUUID()
    const maps = [{ ...seed, fixed: false, group, seed: seed.f }]
    for (const step of [1, -1]) {
      let current = maps[0],
        prev = initial,
        lastSeen = seed.f
      for (let f = seed.f + step; f >= seed.start && f < seed.end; f += step) {
        if (!(step * (s.frames[f].t - s.frames[f - step].t) > 0)) break
        const elapsed = Math.abs(s.frames[f].t - s.frames[current.f].t)
        if (elapsed < 0.06 && f !== seed.start && f !== seed.end - 1) continue
        if (elapsed > 0.25 || Math.abs(s.frames[f].t - s.frames[seed.f].t) > 6) break
        const next = await read(f)
        const found = followCorners(prev, next, current.points, initial, seed.points, {
          gap: current.gap,
          expired: Math.abs(s.frames[f].t - s.frames[lastSeen].t) > 0.25,
        })
        if (!found) break
        const updated = { ...current, ...found, f }
        if (!validLane(updated, s.course, true)) break
        if (found.gap < 0) lastSeen = f
        current = updated
        maps.push(current)
        prev = next
        if (maps.length % 4 === 0) onProgress(maps.length)
      }
    }
    // Only retain an inferred span if its fourth point was reacquired.
    maps.sort((a, b) => a.f - b.f)
    while (maps[0].gap >= 0) maps.shift()
    while (maps.at(-1).gap >= 0) maps.pop()
    return maps
  } finally {
    video.removeAttribute('src')
    video.load()
  }
}
