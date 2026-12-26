// A new selection supersedes the preset within its requested span, including
// frames where the tracker abstains. An old cap must never fill a new gap.
export function* trackingSpans(frames, anchors, cuts) {
  const anchorsByFrame = new Map(anchors.map(a => [a.f, a]))
  const limits = [...new Set([0, frames.length, ...cuts, ...anchorsByFrame.keys()])].sort((a,b)=>a-b)
  const boundaries = new Set(cuts)
  for (let n=0; n<limits.length-1; n++) {
    const start = limits[n], end = limits[n+1]
    const selected = anchorsByFrame.has(start) ||
      (anchorsByFrame.get(end)?.both && !boundaries.has(end))
    yield {start, end, selected}
  }
}

export function mergeTracking(frames, rows, anchors, cuts, preset = []) {
  const result = new Array(frames.length)
  for (const {start, end, selected} of trackingSpans(frames, anchors, cuts)) {
    for (let i=start; i<end; i++) {
      const {t,pts} = frames[i]
      result[i] = {t,pts,...(!selected && !rows[i]?.head ? preset[i] : null),...rows[i]}
    }
  }
  return result
}

const reasons = new Map([
  ['ambiguous','Similar cap nearby'],
  ['occluded','Cap obscured or lost'],
  ['jump','Unexpected motion'],
  ['edge','Cap at frame edge'],
  ['appearance','Cap appearance changed'],
  ['cut','Camera cut'],
])

export function identityBreaks(s) {
  const stops = new Map()
  for (let i=0; i<s.frames.length; i++) {
    for (const {frame,reason,candidate} of s.frames[i].identityStops ?? []) {
      // Another anchor may already have resolved this boundary.
      if (!Number.isInteger(frame) || !s.frames[frame] || s.frames[frame].head ||
          Math.abs(i-frame)!==1 || !reasons.has(reason)) continue
      stops.set(frame, {frame,reason,label:reasons.get(reason),last:i,candidate})
    }
  }
  return [...stops.values()].sort((a,b)=>a.frame-b.frame)
}

export function sameShot(a,b,cuts) {
  return !cuts.some(k=>Math.min(a,b)<k && k<=Math.max(a,b))
}
