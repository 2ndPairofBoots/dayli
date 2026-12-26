// Offline fallback for a paused, same-origin video. Only propose a wall band
// when red float runs terminate on two common lines and only one end meets blue.
export function frameWall({ data, width: w, height: h }) {
  const mask = new Uint8Array(w * h)
  for (let i = 0; i < mask.length; i++) {
    const r = data[i * 4]
    mask[i] = r > 38 && r > data[i * 4 + 1] + 19 && r > data[i * 4 + 2] - 28
  }
  const rows = []
  for (let i = 0; i < mask.length; i++) {
    if (!mask[i]) continue
    const stack = [i]
    mask[i] = 0
    let left = w, right = 0, n = 0, sx = 0, sy = 0, xx = 0, xy = 0, yy = 0
    while (stack.length) {
      const p = stack.pop(), x = p % w, y = Math.floor(p / w)
      left = Math.min(left, x)
      right = Math.max(right, x)
      n++; sx += x; sy += y; xx += x*x; xy += x*y; yy += y*y
      for (let dy = -1; dy <= 1; dy++) {
        for (let dx = -4; dx <= 4; dx++) {
          const q = p + dy*w + dx
          if (x + dx >= 0 && x + dx < w && mask[q]) {
            mask[q] = 0
            stack.push(q)
          }
        }
      }
    }
    if (right - left < Math.max(32, w * .074) || left < 11 || right >= w - 11) continue
    const slope = (xy - sx*sy/n) / (xx - sx*sx/n)
    const variance = (yy - sy*sy/n - slope*(xy - sx*sy/n)) / n
    if (Math.abs(slope) > .36 || variance > 10) continue
    const yAt = x => sy/n + slope*(x - sx/n)
    const a = yAt(left), b = yAt(right)
    if (Math.min(a,b) < 6 || Math.max(a,b) > h-7) continue
    const contrast = (x, y) => {
      let sum = 0
      for (let v = -3; v <= 3; v++) for (let u = -3; u <= 3; u++) {
        const k = 4*((Math.round(y) + v)*w + x + u)
        sum += data[k+2] - data[k]
      }
      return sum / 49
    }
    const l = contrast(left-7, a), r = contrast(right+7, b)
    if (Math.max(l,r) < 45 || Math.abs(l-r) < 20) continue
    rows.push(r > l ? [left,a,right,b,'left'] : [right,b,left,a,'right'])
  }
  if (rows.length < 4 || rows.length > 30) return
  rows.sort((a,b) => a[1]-b[1])
  let best
  for (const a of rows) for (const b of rows) {
    if (a[4] !== b[4] || Math.min(b[1]-a[1], b[3]-a[3]) < .21*h) continue
    const error = (r, k) => Math.abs(r[k] - a[k] - (b[k]-a[k])*(r[k+1]-a[k+1])/(b[k+1]-a[k+1]))
    const group = rows.filter(r => r[4] === a[4] && r[1] >= a[1] && r[1] <= b[1] &&
      Math.max(error(r,0),error(r,2)) <= Math.max(4,w*.011))
    if (group.length < 4 || group.length <= (best?.ropes ?? 0)) continue
    const gaps = group.slice(1).map((r,i) => Math.min(r[1]-group[i][1], r[3]-group[i][3]))
    if (Math.min(...gaps) < h*.025 || Math.max(...gaps) > 5*Math.min(...gaps)) continue
    const pt = (r,k) => [r[k]/w,r[k+1]/h]
    best = { wall:a[4], ropes:group.length, points:[pt(a,0),pt(a,2),pt(b,2),pt(b,0)] }
  }
  return best
}

export function pausedWall(video, time) {
  if (!video.paused || video.seeking || video.readyState < 2 || !Number.isFinite(time) ||
      Math.abs(video.currentTime - time) > .035) return
  const canvas = document.createElement('canvas')
  const ratio = Math.min(1, 640 / Math.max(video.videoWidth, video.videoHeight))
  canvas.width = Math.round(video.videoWidth * ratio)
  canvas.height = Math.round(video.videoHeight * ratio)
  const ctx = canvas.getContext('2d')
  ctx.drawImage(video, 0, 0, canvas.width, canvas.height)
  return frameWall(ctx.getImageData(0, 0, canvas.width, canvas.height))
}
