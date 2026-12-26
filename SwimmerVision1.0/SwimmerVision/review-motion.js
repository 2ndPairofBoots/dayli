// Centered preview filters are independent of playback direction and seek history.
// Keep original frame positions, event times and exported observations intact.
const limbPairs = [
  [1, 3],
  [2, 4],
  [3, 5],
  [4, 6],
  [7, 9],
  [8, 10],
  [9, 11],
  [10, 12],
  [5, 13],
  [6, 14],
  [11, 15],
  [12, 16],
]
const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2])

function stabilizePose(run) {
  const lengths = limbPairs.map(([a, b]) => {
    const samples = run
      .filter((f) => Math.min(f.joints[a][3], f.joints[b][3]) >= 0.75)
      .map((f) => distance(f.joints[a], f.joints[b]))
      .sort((x, y) => x - y)
    return samples.length >= 5 ? samples[Math.floor(samples.length / 2)] : null
  })
  return run.map((f, i) => {
    const joints = f.joints.map((p, k) => {
      const before = run[i - 1],
        after = run[i + 1]
      if (!before || !after || p[3] < 0.55) return p.slice()
      const a = before.joints[k],
        b = after.joints[k]
      if (Math.min(a[3], b[3]) < 0.55) return p.slice()
      const t = (f.t - before.t) / (after.t - before.t)
      const alpha = 0.48 / (1 + (distance(a, b) / 0.1) ** 2)
      return p.map((v, j) => (j === 3 ? v : v + alpha * (a[j] + t * (b[j] - a[j]) - v)))
    })
    // A single depth spike can flip a forearm or shin through the body.
    // Replace only an isolated, anatomically inconsistent estimate, and
    // only when the two neighbouring poses agree on the limb length.
    const corrected = []
    const before = run[i - 1],
      after = run[i + 1]
    if (before && after && after.t - before.t <= 0.12) {
      limbPairs.forEach(([a, b], k) => {
        const target = lengths[k]
        if (!target || target < 0.01 || corrected.includes(a)) return
        const span = distance(f.joints[a], f.joints[b])
        if (Math.abs(span - target) < 0.35 * target) return
        if ([before, f, after].some((frame) => Math.min(frame.joints[a][3], frame.joints[b][3]) < 0.75))
          return
        if (
          [before, after].some(
            (frame) => Math.abs(distance(frame.joints[a], frame.joints[b]) - target) > 0.12 * target,
          )
        )
          return
        const t = (f.t - before.t) / (after.t - before.t)
        const predict = (j) => before.joints[j].slice(0, 3).map((v, c) => v + t * (after.joints[j][c] - v))
        const end = predict(b)
        if (
          distance(predict(a), f.joints[a]) > 0.12 * target ||
          distance(before.joints[b], after.joints[b]) > 0.7 * target ||
          Math.abs(distance(end, f.joints[a]) - target) > 0.15 * target
        )
          return
        joints[b] = [...end, f.joints[b][3]]
        corrected.push(b)
      })
    }
    limbPairs.forEach(([a, b], k) => {
      const target = lengths[k]
      if (!target || Math.min(joints[a][3], joints[b][3]) < 0.55) return
      const span = distance(joints[a], joints[b])
      if (span < 0.001) return
      // Limit the correction so a bad reference length cannot pull the whole chain.
      const scale = Math.min(1.1, Math.max(0.9, target / span))
      for (let j = 0; j < 3; j++) joints[b][j] = joints[a][j] + scale * (joints[b][j] - joints[a][j])
    })
    return corrected.length ? { ...f, joints, previewCorrections: corrected } : { ...f, joints }
  })
}

const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x))
const wide = { x: 0.5, y: 0.5, span: 1, mode: 'wide' }

// A square in normalized coordinates preserves the source aspect ratio.
// No pixel bounds or preview estimates enter timing, pose or export data.
function requiredView(f, direction = 0) {
  const p = f.head ?? f.focus
  if (!p || !p.every(v => Number.isFinite(v) && v >= 0 && v <= 1) ||
      ((f.origin === 'Template match' || f.origin === 'Local match') && !(f.score >= 0.65))) return wide
  const [x, y] = p
  const r = f.radius > 0 ? f.radius : 0.018
  const box = f.bodyBox
  if (f.joints && !f.poseIssue && box?.length === 4 && box.every(v => v >= 0 && v <= 1) &&
      box[2] > box[0] && box[3] > box[1]) {
    const left = Math.min(x - r, box[0]), right = Math.max(x + r, box[2])
    const top = Math.min(y - r, box[1]), bottom = Math.max(y + r, box[3])
    const extent = Math.max(right - left, bottom - top)
    const margin = Math.max(0.04, 0.15 * extent)
    return {
      x: (left + right) / 2 + direction * margin / 2,
      y: (top + bottom) / 2,
      span: Math.min(1, extent + 3 * margin),
      mode: 'pose',
    }
  }
  // With only a cap we cannot identify the feet. Reserve generous space on
  // both sides, especially if an arm, lane boundary or the head is obscured.
  // Measure the width at the swimmer. The bounding box of a long, slanted
  // rope pair changes with its visible length even at constant magnification.
  let laneHeight = 0, laneY = y
  if (f.head && f.laneGuide?.length === 4) {
    const [a, b, c, d] = f.laneGuide
    const at = (u, v) => u[0] <= x && x <= v[0]
      ? u[1] + (v[1] - u[1]) * (x - u[0]) / (v[0] - u[0]) : NaN
    const top = at(a, b), bottom = at(d, c)
    if (0 <= top && top < y && y < bottom && bottom <= 1) {
      laneHeight = bottom - top
      laneY = (top + bottom) / 2
    }
  }
  const span = Math.min(1, Math.max(32 * r, laneHeight * 2,
    f.poseIssue || f.medium === 'Underwater' ? 0.85 : f.head ? 0.52 : 0.67))
  return { x, y: laneY, span, mode: f.head ? 'cap' : 'area' }
}

// Look in both directions, by video time. Wide moments take precedence over
// a tighter crop so the view can back out before a turn, missing frame or cut.
function planViews(s, frames, cuts) {
  const directions = new Map(s.anchors?.map(a => [a.f, a.direction]))
  const turns = new Set(s.events.filter(e => ['Wall', 'Finish', 'Start'].includes(e.type)).map(e => e.f))
  const views = frames.map(f => requiredView(f, directions.get(f.seg)))
  for (let i = 0; i < frames.length; i++) {
    const a = frames[i - 1], b = frames[i]
    if (i && (!(b.t > a.t && b.t - a.t <= 0.12) ||
        ((Number.isInteger(a.seg) || Number.isInteger(b.seg)) && a.seg !== b.seg) ||
        (a.head && b.head && Math.hypot(a.head[0]-b.head[0], a.head[1]-b.head[1]) > 0.18))) {
      cuts.add(i)
    }
  }
  // First smooth the pan and include its displacement in the *required*
  // span. Adding this padding after zoom smoothing caused a pulse every
  // time a cap bobbed away from the smoothed centre.
  const spans = new Array(frames.length)
  for (const [i, v] of views.entries()) {
    if (v.mode === 'wide') {
      spans[i] = 1
      continue
    }
    let x = v.x, y = v.y, weight = 1
    for (const dir of [-1, 1]) {
      for (let j = i + dir; j >= 0 && j < frames.length; j += dir) {
        const dt = Math.abs(frames[j].t - frames[i].t)
        if (dt >= 0.75 || cuts.has(dir > 0 ? j : j + 1) || views[j].mode === 'wide') break
        const w = Math.exp(-0.5 * (dt / 0.21) ** 2)
        x += views[j].x * w
        y += views[j].y * w
        weight += w
      }
    }
    x /= weight
    y /= weight
    // Let small centre corrections use the existing safety margin. Even
    // the tighter pose view has at least one margin (10% of span) left
    // on its leading side after the directional offset.
    const drift = Math.max(Math.abs(x-v.x), Math.abs(y-v.y))
    const padded = v.span + 2 * Math.max(0, drift - 0.08 * v.span)
    spans[i] = cuts.has(i) || cuts.has(i + 1) ? 1 :
      Math.min(1, Math.max(padded, turns.has(i) ? 0.88 : 0))
    frames[i] = { ...frames[i], framing: { x, y, span: spans[i], mode: v.mode } }
  }
  // Hold nearby peaks for 220 ms either side, then ease away. Subtract a
  // time-based allowance independent of this frame's noisy size estimate.
  // A weak or missing cap can widen its neighbours but never supply a centre.
  for (const [i, v] of views.entries()) {
    if (v.mode === 'wide') continue
    let span = spans[i]
    for (const dir of [-1, 1]) {
      for (let j = i + dir; j >= 0 && j < frames.length; j += dir) {
        const dt = Math.abs(frames[j].t - frames[i].t)
        if (dt >= 1.17 || cuts.has(dir > 0 ? j : j + 1)) break
        const t = Math.max(0, (dt - 0.22) / 0.95)
        span = Math.max(span, spans[j] - 0.9 * t * t * (3 - 2 * t))
        if (views[j].mode === 'wide') break
      }
    }
    frames[i].framing.span = span
  }
}

export function focusCrop(frame, maxZoom, reducedMotion = false) {
  const region = reducedMotion ? wide : frame.framing ?? requiredView(frame)
  const span = Math.max(region.span, 1 / Math.max(1, Number(maxZoom) || 1))
  return {
    x: clamp(region.x - span / 2, 0, 1 - span),
    y: clamp(region.y - span / 2, 0, 1 - span),
    span,
    mode: span >= 0.999 ? 'wide' : region.mode,
  }
}

export function stabilizeReview(s) {
  if (s.demo) return s.frames
  const cuts = new Set(s.events.filter((e) => e.type === 'Cut').map((e) => e.f))
  const src = s.frames
  const result = src.slice()
  const point = (f) => f.head ?? f.focus
  const continuous = (i) =>
    i > 0 &&
    !cuts.has(i) &&
    src[i].t > src[i - 1].t &&
    src[i].t - src[i - 1].t <= 0.12 &&
    src[i].seg === src[i - 1].seg &&
    src[i].medium === src[i - 1].medium
  for (let first = 0; first < src.length;) {
    if (!src[first].joints) {
      first++
      continue
    }
    let end = first + 1
    while (end < src.length && src[end].joints && continuous(end)) end++
    stabilizePose(src.slice(first, end)).forEach((f, j) => {
      result[first + j] = f
    })
    first = end
  }
  for (let i = 0; i < src.length; i++) {
    const center = point(src[i])
    if (!center || src[i].origin === 'Manual') continue
    let weight = 1,
      x = center[0],
      y = center[1]
    for (const dir of [-1, 1]) {
      for (let j = i + dir; j >= 0 && j < src.length; j += dir) {
        const dt = Math.abs(src[j].t - src[i].t)
        const q = point(src[j])
        if (dt > 0.14 || !q || !continuous(dir === 1 ? j : j + 1)) break
        const offset = Math.hypot(q[0] - center[0], q[1] - center[1])
        if (offset > 0.09) break
        const w = Math.exp(-0.5 * ((dt / 0.065) ** 2 + (offset / 0.04) ** 2))
        x += q[0] * w
        y += q[1] * w
        weight += w
      }
    }
    result[i] = { ...result[i], crop: [x / weight, y / weight] }
  }
  planViews(s, result, cuts)
  return result
}
