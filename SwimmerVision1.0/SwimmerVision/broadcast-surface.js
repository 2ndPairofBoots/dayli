import { poolCamera, cameraLine, interpolateControls } from './pool-cameras.js'
import { poolPosition, surfaceLine } from './lane-map.js'
import { capGuide } from './cropped-guide.js'

// Presentation geometry for the verified 640 x 360 preview only. Near and far
// rope endpoints are measured separately. These estimates never enter analysis.
function span(top, bottom, height) {
  if (Math.min(top[0], bottom[0]) > 640 || Math.max(top[0], bottom[0]) < 0) return
  const coords = ([x, y]) => [(1000 * x) / 640, (height * y) / 360]
  return surfaceLine(coords(top), coords(bottom), (top[2] * 1000) / 640, (bottom[2] * 1000) / 640)
}

// A red distance marker is visible on several ropes. Unlike a wall
// map, it only constrains one cross-section of the pool. Estimate local
// pixels/metre from marker travel between nearby 10 m crossings and limit
// display to a short interval around this line. Rows hold frame and the
// far/near centres of that red band, all in the same review coordinates.
const sides = [
  // Single red floats mark 15 and 35 m. Use the same physical distance
  // from the start wall on return lengths, with a reversed race direction.
  {
    distance: 15,
    far: 34,
    near: 103,
    rows: [
      [480, 306, 88, 359, 201],
      [503, 290, 90, 255, 206],
      [520, 257, 89, 162, 209],
    ],
  },
  {
    distance: 65,
    far: 35,
    near: 110,
    rows: [
      [1544, 275, 94, 212, 208],
      [1557, 297, 93, 271, 208],
      [1580, 343, 90, 389, 209],
    ],
  },
  {
    distance: 85,
    far: 37,
    near: 112,
    rows: [
      [1990, 259, 97, 196, 222],
      [2007, 300, 97, 286, 221],
      [2024, 331, 96, 372, 221],
    ],
  },
  {
    distance: 165,
    far: 40,
    near: 124,
    rows: [
      [3775, 266, 118, 192, 256],
      [3800, 304, 118, 300, 255],
      [3825, 369, 118, 425, 254],
    ],
  },
  {
    distance: 185,
    far: 58,
    near: 165,
    rows: [
      [4265, 210, 86, 162, 234],
      [4284, 270, 87, 294, 234],
      [4305, 339, 90, 438, 232],
      [4320, 389, 94, 536, 230],
    ],
  },
  {
    distance: 25,
    far: 25,
    near: 105,
    rows: [
      [695, 329, 67, 353, 185],
      [706, 315, 69, 297, 188],
      [717, 299, 71, 239, 189],
      [728, 284, 71, 181, 191],
      [740, 266, 71, 118, 190],
    ],
  },
  {
    distance: 75,
    far: 30,
    near: 110,
    rows: [
      [1755, 261, 74, 118, 220],
      [1779, 290, 74, 229, 220],
      [1805, 324, 74, 356, 218],
    ],
  },
  {
    distance: 125,
    far: 30,
    near: 115,
    rows: [
      [2850, 395, 92, 620, 231],
      [2875, 378, 97, 499, 240],
      [2900, 363, 99, 381, 243],
      [2925, 334, 99, 257, 245],
      [2950, 301, 94, 123, 246],
    ],
  },
  {
    distance: 175,
    far: 41,
    near: 199,
    rows: [
      [4017, 256, 76, 115, 320],
      [4037, 287, 75, 270, 329],
      [4047, 302, 75, 346, 335],
      [4064, 335, 70, 500, 346],
      [4077, 357, 66, 607, 353],
    ],
  },
]
export const sideStarts = sides.map((v) => v.rows[0][0])

export function sideCamera(s, i) {
  if (!s.nationals) return
  const shot = sides.find((v) => v.rows[0][0] <= i && i <= v.rows.at(-1)[0])
  if (!shot) return
  const controls = interpolateControls(shot.rows, s, i)
  if (controls) return { ...shot, ...controls }
}

export function sideLine(shot, d, height) {
  const { row, far, near, distance } = shot
  const delta = poolPosition(d, 50) - poolPosition(distance, 50)
  if (!(Math.abs(delta) <= 2.5)) return
  return span([row[1] + far * delta, row[2], far], [row[3] + near * delta, row[4], near], height)
}

// A panning camera can lose one band before the next one enters. Interpolate
// the *shape* of a transverse line through the current cap, not the swimmer's
// position in the pool. Only the same verified continuous side shot is eligible.
export function relativeSideLine(s, i, current, target, height) {
  if (!s.nationals || s.course !== 50 || !Number.isFinite(current) ||
      !Number.isFinite(target) || Math.abs(target-current) > 2.5 ||
      Math.floor(target/50) !== Math.floor(current/50)) return
  const f = s.frames[i]
  if (f.seg != null || !capGuide(s,i,height)) return
  const lap = Math.floor(current / 50)
  const before = sides.find(v => Math.floor(v.distance/50) === lap &&
    v.rows.at(-1)[0] < i && i - v.rows.at(-1)[0] <= 210)
  if (!before) return
  const after = sides.find(v => v.distance === before.distance+10)
  if (!after) return
  const a = before.rows.at(-1), b = after.rows[0]
  if (i >= b[0] || b[0]-a[0] > 210 ||
      s.events.some(e => ['Cut','Wall','Finish'].includes(e.type) && e.f > a[0] && e.f <= b[0])) return
  const dt = s.frames[b[0]].t - s.frames[a[0]].t
  const t = (f.t-s.frames[a[0]].t)/dt
  if (!(dt > 0 && dt <= 7 && t > 0 && t < 1)) return
  const [x,y] = [640*f.head[0],360*f.head[1]]
  const gap = poolPosition(target,50)-poolPosition(current,50)
  function throughCap({far,near}, [,x1,y1,x2,y2]) {
    const u = (y-y1)/(y2-y1)
    if (!(u >= 0 && u <= 1)) return
    const offset = (x-x1-u*(x2-x1))/(far+u*(near-far))
    if (Math.abs(offset) > 2.5) return
    return [x1+far*offset,y1,x2+near*offset,y2,far,near]
  }
  const left = throughCap(before,a), right = throughCap(after,b)
  if (!left || !right) return
  const [x1,y1,x2,y2,far,near] = left.map((v,k)=>v+t*(right[k]-v))
  // Re-centre after blending the two perspective slopes.
  const correction = x - x1 - (y-y1)*(x2-x1)/(y2-y1)
  return span([x1+correction+gap*far,y1,far], [x2+correction+gap*near,y2,near],height)
}

export function broadcastLine(s, i, f, d, height) {
  if (!s.nationals || !Number.isFinite(d)) return
  const lane = poolCamera(s, i)
  if (lane) return cameraLine(lane, d, height)
  const side = sideCamera(s, i)
  if (side && !f.points?.length) return sideLine(side, d, height)
}
