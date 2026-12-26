import data from './nationals.json' with { type: 'json' }
import { addPoolReview } from './pool-review.js'
import { trackingSpans } from './identity-review.js'
export const link = 'https://www.youtube.com/watch?v=UDf4fPLXZOQ'
export const results =
  'https://www.swimmeetresults.tech/USA-Swimming-Toyota-National-Championships-2026/260728F009.htm'
export const shotNames = [
  'Introduction',
  'Blocks & dive',
  'Underwater · gap',
  'First length',
  '50 m turn',
  'Second length',
  '100 m overhead',
  'Third length',
  '150 m turn',
  'Last length',
  'Finish',
]
export const boundaries = [0, 68, 292, 464, 913, 1543, 2096, 2796, 3115, 3765, 4333, 4800]
export const splits = [32.58, 69.55, 107.06, 146.42]
// Live review is a 30 fps excerpt of a longer broadcast, with zero-based frames.
export function reviewFrame(query) {
  const params = new URLSearchParams(query)
  const frame = params.get('frame')
  const seconds = params.get('t')
  const k = /^\d+$/.test(frame)
    ? Number(frame)
    : /^\d+(\.\d+)?$/.test(seconds)
      ? Math.floor(Number(seconds) * 30 + 1e-8)
      : NaN
  return k >= 0 && k < boundaries.at(-1) ? k : 4047
}
const keyframes = [
  [68, 159, 172],
  [240, 156, 172],
  [266, 156, 172],
  [275, 176, 174],
  [285, 240, 190],
  [291, 280, 220],
  [464, 281, 106],
  [912, 328, 111],
  [913, 319, 207],
  [1225, 485, 197],
  [1244, 511, 198],
  [1260, 477, 198],
  [1295, 385, 197],
  [1335, 289, 194],
  [1395, 248, 174],
  [1542, 243, 158],
  [1543, 287, 125],
  [2095, 306, 121],
  [2096, 353, 241],
  [2163, 343, 243],
  [2230, 299, 245],
  [2297, 248, 246],
  [2349, 211, 250],
  [2375, 211, 252],
  [2400, 243, 252],
  [2450, 290, 251],
  [2498, 330, 252],
  [2540, 361, 254],
  [2600, 389, 254],
  [2650, 418, 258],
  [2700, 441, 258],
  [2750, 457, 258],
  [2795, 476, 259],
  [2796, 335, 144],
  [3114, 389, 154],
  [3115, 394, 203],
  [3455, 491, 199],
  [3477, 533, 198],
  [3496, 491, 187],
  [3542, 349, 176],
  [3603, 252, 180],
  [3650, 183, 170],
  [3764, 140, 148],
  [3765, 333, 137],
  [4332, 307, 148],
  [4333, 236, 184],
  [4645, 136, 190],
  [4656, 144, 186],
  [4799, 169, 174],
]
export function focusTrack(s) {
  const points = new Map(
    [
      ...keyframes,
      ...s.frames.flatMap((f, k) =>
        f.origin === 'Reviewed cap' ? [[k, 640 * f.head[0], 360 * f.head[1]]] : [],
      ),
      ...s.events.filter((e) => e.type === 'Cap apex' && e.xy).map((e) => [e.f, ...e.xy]),
    ].map(([k, x, y]) => [k, [x, y]]),
  )
  const cuts = [
    ...new Set([...boundaries, ...s.events.filter((e) => e.type === 'Cut').map((e) => e.f)]),
  ].sort((a, b) => a - b)
  s.frames.forEach((f) => delete f.focus)
  for (const {start, end, selected} of trackingSpans(s.frames, s.anchors, cuts)) {
    // A stopped manual track must stay wide, even if the preset knows another
    // swimmer's approximate location. Never interpolate across a selection.
    if (selected) continue
    let prev
    for (let k = start; k < end; k++) {
      if (!points.has(k)) continue
      if (prev == null) {
        const [x, y] = points.get(k)
        s.frames[k].focus = [x / 640, y / 360]
      } else {
        let [x, y] = points.get(prev),
          [xx, yy] = points.get(k)
        for (let j = prev; j <= k; j++) {
          let t = (j - prev) / (k - prev)
          s.frames[j].focus = [(x + (xx - x) * t) / 640, (y + (yy - y) * t) / 360]
        }
      }
      prev = k
    }
  }
  for (const a of s.anchors) s.frames[a.f].focus = [...a.head]
}
export function nationals() {
  const frames = Array.from({ length: 4800 }, (_, k) => ({ t: k / 30, pts: k / 30 }))
  const events = []
  function event(f, type, source, xy) {
    events.push({ f, type, source, xy })
  }
  for (const f of boundaries.slice(1, -1)) event(f, 'Cut', 'Reviewed broadcast')
  event(261, 'Start', 'Estimated from TV clock')
  splits.forEach((v, n) =>
    event(
      261 + Math.round(v * 30),
      n === 3 ? 'Finish' : 'Wall',
      'Official split aligned to TV clock',
    ),
  )
  for (const [k, x, y] of data.peaks) event(k, 'Cap apex', 'Reviewed · approximate', [x, y])
  for (const [k, x, y, score] of data.matches) {
    Object.assign(frames[k], {
      head: [x / 640, y / 360],
      score,
      origin: score === 1 ? 'Reviewed cap' : 'Template match',
      medium: 'Above water',
      radius: k > 3900 && k < 4333 ? 0.029 : 0.015,
    })
  }
  addPoolReview(frames, event)
  const s = {
    nationals: true,
    athlete: 'Maddy Huggins',
    reference: link,
    apex: true,
    frames,
    events: events.sort((a, b) => a.f - b.f),
    course: 50,
    race: 200,
    unit: 'm',
    stroke: 'Breaststroke',
    lane: 6,
    url: '/media/nationals',
    key: 'nationals',
    anchors: [],
    checks: splits.map((value, k) => ({ type: 'Official split', at: k + 1, value })),
  }
  focusTrack(s)
  s.official = splits
  return s
}
