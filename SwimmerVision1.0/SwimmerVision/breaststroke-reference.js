// Timing references only. Never drive a pose or fill a missing split with a race mean.
export function finalistSplit(row, lap) {
  const wall = n => n === 0 ? 0 : n === 4 ? row.seconds :
    row.checks?.find(([distance]) => distance === n * 50)?.[1]
  const a = wall(lap - 1), b = wall(lap)
  if (Number.isInteger(lap) && lap >= 1 && lap <= 4 &&
      Number.isFinite(a) && Number.isFinite(b) && b > a) return b - a
}

export function imageEstimate(reading, consensus) {
  return consensus ? reading.consensus?.point :
    reading.score >= .8 ? reading.prediction : null
}

export function jointAgreement(checks, consensus = false, tolerance = 10) {
  let total = 0, visible = 0, matched = 0
  for (const { passed, readings } of Object.values(checks)) {
    if (!passed) continue
    for (const reading of readings) {
      const { target } = reading
      const prediction = imageEstimate(reading, consensus)
      total++
      if (!prediction) continue
      visible++
      if (Math.hypot(target[0]-prediction[0], target[1]-prediction[1]) <= tolerance) matched++
    }
  }
  return { total, visible, matched }
}

export function comparison(root, label) {
  const menu = document.createElement('select')
  menu.setAttribute('aria-label', 'European finalist')
  const title = document.createElement('h2')
  title.textContent = 'Women’s 200 m breaststroke · Paris 2026'
  const values = document.createElement('div')
  values.className = 'referenceValues'
  const source = document.createElement('a')
  source.textContent = 'Final analysis ↗'
  const note = document.createElement('small')
  note.textContent = 'European Championships · 50 m pool. Rates use different sampling windows. No joint data.'
  let rows = [], sample
  function render() {
    root.hidden = !sample
    if (!sample || !rows.length) return
    const ref = rows[menu.selectedIndex]
    const { lap, seconds, rate, breakout } = sample
    source.href = ref.technique.source
    values.replaceChildren()
    const add = text => {
      const cell = document.createElement('span')
      cell.textContent = text
      values.append(cell)
    }
    for (const heading of [`Length ${lap}`, label, 'Finalist', 'Difference']) add(heading)
    function metric(name, actual, reference, digits) {
      const fmt = n => Number.isFinite(n) ? n.toFixed(digits) : '—'
      add(name)
      add(fmt(actual))
      add(fmt(reference))
      const diff = Number.isFinite(actual) && Number.isFinite(reference) ? actual - reference : NaN
      add((diff > 0 ? '+' : '') + fmt(diff))
    }
    metric('Split (s)', seconds, finalistSplit(ref, lap), 2)
    metric('Rate vs race mean (cycles/min)', rate, ref.technique.cpm, 1)
    metric('Breakout (m)', breakout, ref.technique.breakouts?.[lap - 1], 2)
  }
  menu.onchange = render
  async function load() {
    const day = await (await fetch('/atlas/latest.json')).json()
    const events = await (await fetch(`/atlas/${day}/races.json`)).json()
    rows = events['LCM-F-200-BREASTSTROKE'].rows
      .filter(r => r.technique && r.city === 'Paris' && r.date.startsWith('2026-08'))
      .sort((a,b) => a.seconds - b.seconds)
    if (!rows.length) throw new Error('No reference event')
    for (const r of rows) menu.add(new Option(`${r.name} · ${r.time}`))
    root.replaceChildren(title, menu, values, note, source)
    render()
  }
  let requested = false
  return next => {
    sample = next
    if (!requested && next) {
      requested = true
      root.textContent = 'Loading local race references…'
      load().catch(() => { root.textContent = 'European final data unavailable in this archive.' })
    }
    render()
  }
}
