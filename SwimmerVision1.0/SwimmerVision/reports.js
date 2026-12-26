import { speeds, finite, mean, peak, comparisons, alternating } from './metrics.js'
import { names } from './sample.js'
import { boundaries, shotNames, results } from './nationals.js'
import { identityBreaks } from './identity-review.js'
import { midpointChecks } from './pool-review.js'
import { zipSync, strToU8 } from 'fflate'
export const fmt = (v, d = 2) => (finite(v) ? v.toFixed(d) : '—')
export const time = (s) => {
  if (!finite(s)) return '—'
  const value = Math.round(s * 100)
  return [Math.floor(value / 6000), Math.floor(value / 100) % 60, value % 100]
    .map((x) => String(x).padStart(2, '0'))
    .join(':')
    .replace(/:(\d\d)$/, '.$1')
}
export const escape = (s) =>
  String(s).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('"', '&quot;')
export function table(head, rows) {
  if (!rows.length)
    return '<p>No supported intervals yet. Mark the required events in the workspace.</p>'
  return (
    '<div class="scroll"><table><thead><tr>' +
    head.map((h) => '<th>' + h + '</th>').join('') +
    '</tr></thead><tbody>' +
    rows
      .map(
        ([attr, ...r]) =>
          '<tr ' + attr + '>' + r.map((v) => '<td>' + (v ?? '—') + '</td>').join('') + '</tr>',
      )
      .join('') +
    '</tbody></table></div>'
  )
}
const panel = (title, body, sub = '') =>
  '<div class="panel report"><h2>' + title + '</h2><p>' + sub + '</p>' + body + '</div>'
const range = (r) => (finite(r.a) && finite(r.b) ? 'data-range="' + r.a + ',' + r.b + '"' : '')
const span = (r) => (finite(r.a) && finite(r.b) ? r.a + ' – ' + r.b : '—')
function kickGroups(s, m) {
  const groups = []
  for (const l of m.laps) {
    for (const type of ['Surface kick', 'Kick']) {
      const kicks = s.events.filter((e) => e.f >= l.a && e.f < l.b && e.type === type)
      if (!kicks.length) continue
      const a = kicks[0].f,
        b = kicks.at(-1).f
      const rate =
        b > a && !s.events.some((e) => e.type === 'Cut' && e.f > a && e.f <= b)
          ? (60 * (kicks.length - 1)) / (s.frames[b].t - s.frames[a].t)
          : null
      groups.push({
        lap: l.lap,
        kind: type === 'Kick' ? 'Underwater' : 'Surface',
        a,
        b,
        rate,
        kicks,
      })
    }
  }
  return groups
}
function sectionReport(m) {
  return panel(
    'Within-length splits',
    table(['Length', 'Section', 'Time (s)', 'm/s', 'Cycles/min', 'Endpoints', 'Replay'],
      m.sectors.map(r => [
        range(r), r.lap, r.name, fmt(r.seconds), fmt(r.speed), fmt(r.cpm, 1), r.method,
        '<button ' + range(r) + '>Frames ' + span(r) + '</button>',
      ])),
    'Use Add event to mark 15, 25, 35 and 45 m in a 50 m pool. A 25 m pool uses 15 m to the wall. ' +
    'Calibrated tracking can supply missing crossings. Each interval requires a complete length and an uninterrupted shot.',
  )
}
function poolSummary(s, m) {
  const kicks = kickGroups(s, m)
  return (
    panel(
      'Middle 20 m · compare lengths',
      table(
        ['Length', 'Frames', 'Time (s)', 'Avg m/s', 'Cycles/min', 'Est. m/cycle'],
        m.middles.map((r) => [
          range(r),
          r.lap,
          span(r),
          fmt(r.seconds),
          fmt(r.speed),
          fmt(r.cpm, 1),
          fmt(r.dpc),
        ]),
      ),
      'Same direction, 15 m to 35 m. Only uninterrupted shots qualify. Compare changes in speed with stroke rhythm and estimated distance per cycle.',
    ) +
    panel(
      '10 m sections · lane 6',
      table(
        ['Length', 'Within length', 'Frames', 'Time (s)', 'Avg m/s', 'Cycles/min', 'Est. m/cycle'],
        m.sectors.map((r) => [
          range(r),
          r.lap,
          r.name,
          span(r),
          fmt(r.seconds),
          fmt(r.speed),
          fmt(r.cpm, 1),
          fmt(r.dpc),
        ]),
      ),
      'Select a section to replay it. Speed uses the time between observed rope crossings in one shot. Distance per cycle here is a proxy using section speed and mean duration of overlapping cap cycles.',
    ) +
    panel(
      'Visible breaststroke kicks · partial counts',
      table(
        ['Length', 'Phase', 'Kicks seen', 'Kicks/min', 'Frames'],
        kicks.map((r) => [
          range({ a: Math.max(0, r.a - 10), b: Math.min(s.frames.length - 1, r.b + 10) }),
          r.lap,
          r.kind,
          r.kicks.length,
          fmt(r.rate, 1),
          r.kicks.map((e) => e.f).join(', '),
        ]),
      ),
      'The overhead view shows leg spread around the 100 m turn. Tempo uses the first and last marked spread. Dolphin kicks and full-race totals are unresolved.',
    )
  )
}
export function report(s, m) {
  const { unit: u } = s,
    V = u + '/s',
    { laps, cycles, segments, halves } = m
  let change = ''
  if (halves.length === 2) {
    let [a, b] = halves
    change =
      'Second half change · ' +
      [
        ['speed', V],
        ['surface', 'surface ' + V],
        ['cpm', 'cycles/min'],
        ['dpc', u + '/cycle'],
      ]
        .map(([k, t]) => (finite(a[k]) && finite(b[k]) ? fmt(b[k] - a[k]) + ' ' + t : '— ' + t))
        .join('  /  ')
  }
  return (
    panel(
      'Lap splits' + (m.total ? ' · ' + time(m.total.seconds) + ' overall' : ''),
      m.wallsComplete === false
        ? '<p>Check the wall marks. Mark each turn once, in order, to see lap and half splits.</p>'
        : table(
        [
          'Length',
          'Frames',
          'Split',
          'Elapsed',
          'Avg ' + V,
          s.apex ? 'Cap peaks' : alternating(s.stroke) ? 'Arm entries' : 'Entries',
          'Cycles',
          'Cycles/min',
          u + '/cycle',
        ],
        laps.map((l) => [
          range(l),
          l.lap,
          span(l),
          time(l.seconds),
          time(l.cumulative),
          fmt(l.speed),
          l.entries || '—',
          l.count || '—',
          fmt(l.cpm, 1),
          fmt(l.dpc),
        ]),
      ),
      (s.demo
        ? 'Synthetic events'
        : s.nationals || s.result
          ? 'Unchanged race marks use meet times. Edited marks use video timestamps.' +
            (s.nationals ? ' Partial cap observations.' : '')
          : finite(m.start)
            ? 'Visible cue'
            : 'Video-relative · no start cue') +
        ' · Select a row to inspect its interval. A dash means the required evidence is missing.',
    ) +
    (s.nationals ? poolSummary(s, m) : u === 'm' ? sectionReport(m) : '') +
    panel(
      'Race pacing',
      table(
        ['Half', 'Frames', 'Time', 'Avg ' + V, 'Surface ' + V, 'Cycles/min', u + '/cycle'],
        halves.map((h) => [
          range(h),
          h.name,
          span(h),
          time(h.seconds),
          fmt(h.speed),
          fmt(h.surface),
          fmt(h.cpm, 1),
          fmt(h.dpc),
        ]),
      ),
      s.nationals
        ? 'Only overall speed uses full halves. Surface speed and distance per cycle cover a few calibrated cycles in different parts of the pool.'
        : change || 'Add a start, halfway crossing or wall, and finish to compare halves.',
    ) +
    panel(
      s.stroke === 'Backstroke'
        ? 'Backstroke · underwater and breakout'
        : 'Starts, turns & underwaters',
      table(
        [
          'Length',
          'Breakout frame',
          'To breakout (s)',
          'To breakout (' + u + ')',
          'Underwater ' + V,
          'Kicks',
          'Kicks/min',
          '15 m (s)',
          'Surface ' + V,
        ],
        laps.map((l) => [
          range({ a: l.a, b: l.out }),
          l.lap,
          l.out,
          fmt(l.breakTime),
          fmt(l.breakDistance),
          fmt(l.underwater),
          l.kicks || '—',
          fmt(l.tempo, 1),
          fmt(l.split15),
          fmt(l.surface),
        ]),
      ),
      'Underwater speed starts at water entry or push-off. Breakout time starts at the cue or wall. Select a row to review the breakout.',
    ) +
    panel(
      'Race phases',
      table(
        ['Length', 'Segment', 'Frames', 'Time (s)', 'Distance (' + u + ')', V, 'Method'],
        segments.map((r) => [
          range(r),
          r.lap,
          r.name,
          span(r),
          fmt(r.seconds),
          fmt(r.d),
          fmt(r.speed),
          r.method,
        ]),
      ),
    ) +
    panel(
      'Stroke cycles',
      table(
        [
          'Cycle',
          'Length',
          'Frames',
          'Opposite entry',
          'Duration (s)',
          'Cycles/min',
          u + '/cycle',
          V,
        ],
        cycles.map((r, i) => [
          range(r),
          i + 1,
          r.lap,
          span(r),
          r.opposite,
          fmt(r.seconds),
          fmt(r.cpm, 1),
          fmt(r.d),
          fmt(r.speed),
        ]),
      ),
      s.apex
        ? 'Same-shot breath cycles only. Individual distances use the wall and 25 m rope scale overhead or the 5 m red zone near the finish. Camera angle and head height introduce error. A blank means no supported scale.'
        : 'Only complete cycles are included. Click a cycle to see its start and end on the timeline.',
    )
  )
}
function coverageByShot(s) {
  const starts = [0, ...s.events.filter((e) => e.type === 'Cut' && e.f > 0).map((e) => e.f)]
  return starts.map((a, k) => {
    const end = starts[k + 1] ?? s.frames.length
    const frames = s.frames.slice(a, end)
    const caps = frames.filter((f) => f.head).length
    const areas = frames.filter((f) => !f.head && f.focus).length
    return {
      name: shotNames[boundaries.indexOf(a)] ?? 'Added shot',
      a,
      b: end - 1,
      caps,
      areas,
      gaps: frames.length - caps - areas,
    }
  })
}
export function poseRuns(s) {
  const cuts = new Set(s.events.filter(e=>e.type==='Cut').map(e=>e.f))
  const runs=[]
  s.frames.forEach((f,i)=>{
    const status=f.joints?(s.demo?'Synthetic':'Model estimate'):f.poseIssue?'Withheld · '+f.poseIssue:!f.head?'No cap':s.pose?'No estimate':'Inference off'
    const previous=runs.at(-1)
    if(!previous||previous.status!==status||cuts.has(i)||f.seg!==s.frames[i-1]?.seg){
      runs.push({a:i,b:i,status})
    }else previous.b=i
  })
  return runs
}
import {propulsion} from './stroke-phases.js'
import {residuals} from './measurement.js'
export function validation(s, m) {
  const stops = identityBreaks(s)
  const count = (fn) => fmt((100 * s.frames.filter(fn).length) / s.frames.length, 1) + '%'
  let rows = comparisons(s, m)
  let noise = s.frames.map((f, i) => ({
    ...f,
    d: finite(f.d) ? f.d + 0.03 * Math.sin(i * 1.79) : null,
  }))
  return (
    panel(
      'Footage coverage',
      table(
        ['Cap observations', 'Lane position', 'Smoothed speed', 'Pose', 'Cuts'],
        [
          [
            '',
            count((f) => f.head),
            count((f) => finite(f.d)),
            count((_, i) => finite(m.samples[i].speed)),
            count((f) => f.joints),
            s.events.filter((e) => e.type === 'Cut').length,
          ],
        ],
      ),
      (s.demo
        ? 'Synthetic fixture · No field accuracy claims.'
        : 'Tracked cap center · Review identity and pool geometry before using these values.') +
        ' Coverage is the fraction of indexed frames, including gaps.',
    ) +
    (stops.length ? panel('Check swimmer identity',
      table(['First unsupported frame','Video time','Reason','Last match'],
        stops.map(({frame,last,label})=>['','<button data-jump="'+frame+'">Review '+frame+'</button>',
          time(s.frames[frame].t),label,last])),
      'The tracker paused. Check the original video, find the same cap in a clear frame and select it again. A match score cannot confirm identity.') : '') +
    (s.nationals
      ? panel(
          'Lane 6 by camera shot',
          table(
            ['Shot', 'Video time', 'Frames', 'Cap', 'Area only', 'Gap'],
            coverageByShot(s).map((r) => [
              range(r),
              r.name,
              time(s.frames[r.a].t),
              span(r),
              r.caps,
              r.areas,
              r.gaps,
            ]),
          ),
          'Counts are frames. Cap includes automatic template and local matches. Area only is an approximate crop for review. Select a shot to jump to its first frame.',
        )
      : '') +
    panel(
      'Pose coverage by interval',
      '<details><summary>Show intervals · '+poseRuns(s).length+'</summary>'+
        table(['Source frames','Start time','Frame count','Status'],poseRuns(s).map(r=>[
          range(r),span(r),time(s.frames[r.a].t),r.b-r.a+1,escape(r.status)
        ]))+'</details>',
      'Select an interval to review the source. Withheld estimates are excluded from motion exports. Gaps stay empty across camera cuts.'
    ) +
    panel(
      'Reference error by measurement',
      table(['Reference','Pairs','Bias','Mean absolute error','Root mean square error'],
        residuals(rows).map(r=>['',r.type,r.n,fmt(r.bias,3),fmt(r.mae,3),fmt(r.rmse,3)])),
      'Split errors use seconds, breakouts use frames, landmarks use pool units and entries use counts. Only matched pairs contribute. '+(s.nationals||s.demo?'Preset checks use shared inputs and cannot establish independent accuracy.':'Use independent landmarks outside your calibration points.')
    ) +
    panel(
      'Reference checks',
      table(
        ['Reference', 'Lap or frame', 'Expected', 'Observed', 'Signed error', ''],
        rows.map((r, i) => [
          '',
          r.type,
          r.at,
          r.value,
          fmt(r.observed, 3),
          fmt(r.error, 3),
          '<button data-remove="' + i + '">Remove</button>',
        ]),
      ) + '<div class="group"><button id="reference">Add reference</button></div>',
      'Compare cumulative official seconds, manual entry counts, breakout frame indices, or independent distance landmarks (' +
        s.unit +
        '). Error = observed − expected. ' +
        (s.nationals
          ? 'The preset split markers use these same results. Residuals reflect frame rounding, not a separate timing test.'
          : s.demo
            ? 'Demo references are synthetic regression targets.'
            : 'No reference means no measured error.'),
    ) +
    panel(
      'Peak speed sensitivity',
      table(
        ['Window', 'Peak (' + s.unit + '/s)', 'With perturbation', 'Change'],
        [0.32, 0.64, 1].map((w) => {
          let vals = [s.frames, noise].map((F) => peak(speeds(F, w).map((v) => v.speed)))
          return [
            '',
            fmt(w) + ' s',
            ...vals.map((v) => fmt(v, 3)),
            vals.every(finite) ? fmt(vals[1] - vals[0], 3) : '—',
          ]
        }),
      ),
      'Deterministic ±0.03 ' +
        s.unit +
        ' sinusoidal position noise at 1.79 radians/frame. A sensitivity check, independent of actual tracking error.',
    ) +
    panel(
      'Measurement limits',
      '<p>Roll, joint angles and asymmetry are unavailable without validated camera geometry and joint accuracy. A single-view pose is model inference. Review occlusion, reflections, camera movement and any missing events.</p>',
      'Timing uses zero-based display frames and presentation timestamps. Scrubbing, play speed and loops share one source clock.',
    )
  )
}
function csv(rows) {
  const quote = (x) => '"' + String(x ?? '').replaceAll('"', '""') + '"'
  let [first, ...rest] = rows
  return strToU8([first, ...rest].map((r) => r.map(quote).join(',')).join('\r\n') + '\r\n')
}
export function archive(s, m, binary) {
  let files = {},
    F = s.frames,
    u = s.unit
  function add(name, rows) {
    files[name + '.csv'] = csv(rows)
  }
  const stops = identityBreaks(s)
  if (stops.length) add('tracking_stops', [
    ['first_unsupported_frame','video_s','last_supported_frame','reason','review_action'],
    ...stops.map(({frame,last,reason})=>[frame,F[frame].t,last,reason,'Verify identity and reselect cap']),
  ])
  let conf = s.demo
    ? 'synthetic'
    : s.nationals || s.result
      ? 'approximate video frame'
      : 'manual events, unverified'
  if (m.sectors?.length) add('within_length', [
    ['length','interval','start_frame','end_frame','seconds','m_per_s','cycles_per_min','method'],
    ...m.sectors.map(r => [r.lap,r.name,r.a,r.b,r.seconds,r.speed,r.cpm,r.method]),
  ])
  add('measurements', [
    [
      'frame',
      'source_pts_s',
      'video_s',
      'distance_' + u,
      'speed_' + u + '_s',
      'speed_from',
      'speed_to',
      'window_s',
      'lap',
      'phase',
      'last_cycle_from',
      'last_cycle_to',
      'last_cycles_min',
      'last_' + u + '_cycle',
      'source',
      'tracking_confidence',
      'speed_min_confidence',
      'pose_source',
      'cap_x_fraction',
      'cap_y_fraction',
      'medium',
      'distance_method',
      'interval_mean_speed_' + u + '_s',
      'interval_from',
      'interval_to',
      'interval_method',
    ],
    ...F.map((f, i) => {
      let r = m.samples[i],
        c = r.cycle
      return [
        i,
        f.pts ?? f.t,
        f.t,
        f.d ?? r.markDistance,
        r.speed,
        r.a,
        r.b,
        m.window,
        r.lap,
        r.phase,
        c?.a,
        c?.b,
        c?.cpm,
        c?.d,
        f.origin || 'gap',
        f.score,
        r.q,
        f.joints ? (s.demo ? 'synthetic' : 'inferred') : 'gap',
        f.head?.[0],
        f.head?.[1],
        f.medium,
        f.pool
          ? f.pool.base === 100
            ? 'Overhead 25 m rope scale'
            : 'Local 5 m rope scale'
          : finite(r.markDistance)
            ? 'Reviewed crossing'
            : finite(f.d)
              ? f.origin
              : '',
        (r.direct ?? r.sector)?.speed,
        (r.direct ?? r.sector)?.a,
        (r.direct ?? r.sector)?.b,
        (r.direct ?? r.sector)?.method,
      ]
    }),
  ])
  add('events', [
    ['frame', 'video_s', 'source_pts_s', 'event', 'source', 'confidence'],
    ...s.events.map((e) => [
      e.f,
      F[e.f].t,
      F[e.f].pts ?? F[e.f].t,
      e.type,
      e.source,
      e.source === 'Synthetic' ? 'synthetic' : 'review required',
    ]),
  ])
  add('cycles', [
    [
      'lap',
      'from',
      'to',
      'opposite_entry',
      'from_s',
      'to_s',
      'duration_s',
      'cycles_min',
      u + '_cycle',
      u + '_s',
      'source',
      'confidence',
      'position_confidence',
    ],
    ...m.cycles.map((c) => [
      c.lap,
      c.a,
      c.b,
      c.opposite,
      F[c.a].t,
      F[c.b].t,
      c.seconds,
      c.cpm,
      c.d,
      c.speed,
      c.method,
      conf,
      F[c.a].pool && finite(c.d)
        ? 'approximate rope scale'
        : finite(c.d)
          ? Math.min(F[c.a].score, F[c.b].score)
          : null,
    ]),
  ])
  add('splits', [
    [
      'lap',
      'from',
      'to',
      'split_s',
      'elapsed_s',
      'mean_' + u + '_s',
      s.apex ? 'observed_cap_peaks' : 'entries',
      'cycles',
      'cycles_min',
      u + '_cycle',
      'breakout_frame',
      'to_breakout_s',
      'to_breakout_' + u,
      'underwater_' + u + '_s',
      'kicks',
      'kicks_min',
      'kick_from',
      'kick_to',
      '15m_s',
      'source',
      'confidence',
      'course_m',
      'stroke',
    ],
    ...m.laps.map((l) => [
      l.lap,
      l.a,
      l.b,
      l.seconds,
      l.cumulative,
      l.speed,
      l.entries || null,
      l.count || null,
      l.cpm,
      l.dpc,
      l.out,
      l.breakTime,
      l.breakDistance,
      l.underwater,
      l.kicks || null,
      l.tempo,
      l.kickA,
      l.kickB,
      l.split15,
      l.method,
      conf,
      s.unit==='m'?s.course:null,
      s.stroke,
    ]),
  ])
  add('segments', [
    [
      'lap',
      'segment',
      'from',
      'to',
      'duration_s',
      'distance_' + u,
      u + '_s',
      'method',
      'confidence',
    ],
    ...m.segments.map((l) => [l.lap, l.name, l.a, l.b, l.seconds, l.d, l.speed, l.method, conf]),
  ])
  if (s.nationals) {
    add('rope_sections', [
      [
        'lap',
        'section',
        'from',
        'to',
        'seconds',
        'mean_m_s',
        'cycle_from',
        'cycle_to',
        'overlapping_cycles',
        'cycles_min',
        'proxy_m_cycle',
        'method',
        'confidence',
      ],
      ...[...m.sectors, ...m.middles].map((r) => [
        r.lap,
        r.name,
        r.a,
        r.b,
        r.seconds,
        r.speed,
        r.cycleA,
        r.cycleB,
        r.count,
        r.cpm,
        r.dpc,
        r.method,
        'approximate crossing and rhythm',
      ]),
    ])
    add('overhead_landmarks', [
      ['frame', 'wall_x_px', 'midpoint_x_px', 'span_px', 'preview_width_px'],
      ...midpointChecks.map(([i, w, p]) => [i, w, p, p - w, 640]),
    ])
    add('scale_checks', [
      [
        'frame',
        'source_s',
        'wall_m',
        'direction',
        'cap_x_px',
        'wall_x_px',
        'red_end_x_px',
        'scale_px_per_m',
        'held_out_5m_error_m',
        'preview_width_px',
        'distance_m',
        'sensitivity_min_m',
        'sensitivity_max_m',
        'confidence',
      ],
      ...F.flatMap((f, i) =>
        f.pool
          ? [
              [
                i,
                f.t,
                f.pool.base,
                f.pool.direction,
                f.pool.x,
                f.pool.wall,
                f.pool.red,
                f.pool.pixelsPerM,
                f.pool.base === 100 ? (f.pool.red - f.pool.wall) / f.pool.pixelsPerM - 5 : null,
                640,
                f.d,
                f.pool.min,
                f.pool.max,
                'approximate local linear scale',
              ],
            ]
          : [],
      ),
    ])
    add('visible_kicks', [
      [
        'lap',
        'phase',
        'observed_count',
        'first_frame',
        'last_frame',
        'kicks_min',
        'frames',
        'confidence',
      ],
      ...kickGroups(s, m).map((r) => [
        r.lap,
        r.kind,
        r.kicks.length,
        r.a,
        r.b,
        r.rate,
        r.kicks.map((e) => e.f).join(' '),
        'partial observations only',
      ]),
    ])
    add('shots', [
      [
        'shot',
        'first_frame',
        'last_frame',
        'source_start_s',
        'cap_frames',
        'area_only_frames',
        'gap_frames',
      ],
      ...coverageByShot(s).map((r) => [r.name, r.a, r.b, F[r.a].t, r.caps, r.areas, r.gaps]),
    ])
    add('lane_review', [
      [
        'frame',
        'source_s',
        'cap_x_fraction',
        'cap_y_fraction',
        'cap_source',
        'match_score',
        'review_center_x_fraction',
        'review_center_y_fraction',
        'framing',
      ],
      ...F.map((f, i) => [
        i,
        f.t,
        f.head?.[0],
        f.head?.[1],
        f.origin,
        f.score,
        (f.head ?? f.focus)?.[0],
        (f.head ?? f.focus)?.[1],
        f.head ? 'cap' : f.focus ? 'estimated display only' : 'gap',
      ]),
    ])
  }
  add('reviewed_arm_phases',[['side','start_frame','end_frame','seconds','coordination_pct'],...propulsion(s).map(r=>[r.side,r.a,r.b,r.seconds,r.index??''])])
  add('measurement_errors', [['type','pairs','bias','mae','rmse'],...residuals(comparisons(s,m)).map(r=>[r.type,r.n,r.bias,r.mae,r.rmse])])
  add('references', [
    ['type', 'lap_or_frame', 'units', 'expected', 'observed', 'signed_error', 'source'],
    ...comparisons(s, m).map((r) => [
      r.type,
      r.at,
      { 'Official split': 's', Entries: 'entries', Breakout: 'frames', Landmark: u }[r.type],
      r.value,
      r.observed,
      r.error,
      s.demo
        ? 'synthetic'
        : s.nationals && r.type === 'Official split' && s.official[r.at - 1] === r.value
          ? results
          : 'manual reference',
    ]),
  ])
  add('pacing', [
    [
      'half',
      'from',
      'to',
      'duration_s',
      u + '_s',
      'surface_' + u + '_s',
      'cycles_min',
      u + '_cycle',
      'source',
      'confidence',
    ],
    ...m.halves.map((r) => [
      r.name,
      r.a,
      r.b,
      r.seconds,
      r.speed,
      r.surface,
      r.cpm,
      r.dpc,
      r.method,
      conf,
    ]),
  ])
  add('pose_intervals', [
    ['first_frame','last_frame','start_s','end_frame_s','frames','status'],
    ...poseRuns(s).map(r=>[r.a,r.b,F[r.a].t,F[r.b].t,r.b-r.a+1,r.status]),
  ])
  add('pose_mapping', [
    [
      'frame',
      'animation_s',
      'source_pts_s',
      'source',
      'available',
      ...names.map((n) => n + '_visibility'),
    ],
    ...F.map((f, i) => [
      i,
      f.t,
      f.pts ?? f.t,
      s.demo ? 'synthetic' : 'model inference',
      !!f.joints,
      ...names.map((_, k) => f.joints?.[k][3]),
    ]),
  ])
  if(s.stereo?.length) files['stereo-estimates.json']=strToU8(JSON.stringify(s.stereo,null,2))
  files['settings.json'] = strToU8(
    JSON.stringify(
      {
        course: s.course,
        athlete: s.athlete,
        reference: s.reference,
        officialResults: s.nationals ? results : undefined,
        cycleMarker: s.apex ? 'Visible cap apex (estimate)' : undefined,
        unit: u,
        race: s.race,
        stroke: s.stroke,
        lane: s.lane,
        anchors: s.anchors,
        checks: s.checks,
        window: m.window,
        demo: s.demo,
        secondaryOffset: s.offset,
      },
      null,
      2,
    ),
  )
  if (binary) files['replay.glb'] = new Uint8Array(binary)
  return zipSync(files, { level: 4 })
}
