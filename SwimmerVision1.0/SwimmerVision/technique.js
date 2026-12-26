// Original illustrative stroke mechanics. No athlete identity or inferred landmarks.
const { sin, cos, PI } = Math,
  tau = 2 * PI;
const clamp = (x) => Math.max(0, Math.min(1, x));
const smooth = (x) => {
  const t = clamp(x);
  return t * t * (3 - 2 * t);
};
const mix = (a, b, t) => a + (b - a) * t;
export const order = ["Butterfly", "Backstroke", "Breaststroke", "Freestyle"];
const rates = {
  Butterfly: 49,
  Backstroke: 42,
  Breaststroke: 36,
  Freestyle: 46,
};
export function discipline(stroke, lap, count) {
  return stroke === "Medley" ? order[Math.floor((4 * lap) / count)] : stroke;
}
// Spherical segment directions keep the long bones at fixed length.
function bone(p, len, a, z) {
  const planar = len * cos(z);
  return [p[0] + planar * cos(a), p[1] + planar * sin(a), p[2] + len * sin(z)];
}
function roll([x, y, z], a) {
  return [x, y * cos(a) - z * sin(a), z * cos(a) + y * sin(a)];
}
function pitch([x, y, z], a) {
  return [x * cos(a) - y * sin(a), x * sin(a) + y * cos(a), z];
}
function yaw([x, y, z], a) {
  return [x * cos(a) - z * sin(a), y, x * sin(a) + z * cos(a)];
}
function pulse(p, start, peak, end) {
  return (
    smooth((p - start) / (peak - start)) *
    (1 - smooth((p - peak) / (end - peak)))
  );
}
function surfaceBone(p,len,a,z,streamZ,surface,side){
  // Blend directions in Cartesian space so crossing ±pi cannot reverse the arm.
  const [x,y,w]=bone([0,0,0],1,a,z)
  const v=[mix(cos(streamZ),x,surface),y*surface,mix(sin(streamZ),w,surface)]
  // Route a recovering arm through the side rather than through the torso.
  const detour=4*surface*(1-surface)*smooth((-x-.4)/.45)
  v[2]+=side*.95*detour
  const scale=len/Math.max(1e-10,Math.hypot(...v))
  return p.map((n,i)=>n+v[i]*scale)
}
// Illustrative angular paths in a swimmer-centred frame (+x is down the lane).
// The two alternating strokes roll opposite ways in their own anatomical frame.
const rollSign = style => style === 'Backstroke' ? 1 : -1

// Studio cycles start with the outsweep, whereas strokes.js measures from
// one cap apex to the next. Eight marked intervals in the local review put
// visible leg spread ~23–29% of a cycle after the apex. This informs timing
// only: the following angles and paths are illustrative, not reconstructed.
export const breastPhases = Object.freeze({
  catch: .2, insweep: .26, breath: .36, reach: .4, kick: .54, spread: .605, glide: .79,
})
const br = breastPhases
const breastRise = p => pulse(p, .13, br.breath, .56)

// Interpolate directions, not joint positions. Monotone Hermite tangents
// avoid overshooting tight bends or stopping at every intermediate key.
function angularPath(rows) {
  const slopes = rows.map((row, i) => row.map((v, k) => {
    if (!i || i === rows.length - 1) return 0
    const left = rows[i - 1], right = rows[i + 1]
    const a = (v - left[k]) / (row[0] - left[0])
    const b = (right[k] - v) / (right[0] - row[0])
    return a * b > 0 ? 2 * a * b / (a + b) : 0
  }))
  return p => {
    const i = rows.findIndex(row => row[0] > p)
    if (i < 1) return rows[i === 0 ? 0 : rows.length - 1].slice(1)
    const a = rows[i - 1], b = rows[i], dt = b[0] - a[0], t = (p - a[0]) / dt
    return b.slice(1).map((v, k) => mix(a[k + 1], v, smooth(t)) +
      dt * t * (1 - t) * ((1 - t) * slopes[i - 1][k + 1] - t * slopes[i][k + 1]))
  }
}

// Phase, then pitch and outward angle (radians) of upper arm, forearm,
// hand. Keep the elbows high in the catch, fold beneath the chin, then
// drive the hands forward as the head returns between the arms.
const streamline = [0, 0, 0, -.36, 0, -.32]
const reach = [0, -.13, 0, -.225, 0, -.2]
const breastArms = angularPath([
  [0, ...reach],
  [.12,     -.06, .39, -.22,  .22, -.35,  .3],
  [br.catch,-.16, .76, -.87,  .32,-1.12,  .15],
  [br.insweep,-.4,1.17,-1.39,-.22,-1.51, -.45],
  [.33,    -1.14, .98, -.93, -.91, -.62,-1.04],
  [br.reach,-.99, .54, -.27, -.98, -.03, -.59],
  [.46,     -.6,  .15,  .13, -.58,  .18, -.22],
  [br.kick,-.06, -.1,  .03, -.25,  .04, -.22],
  [.59, ...reach],
])

// Single pull to the thighs, then a narrower, bent-elbow return under the
// body. Both ends match the streamline exactly, including fingertip pitch.
const pulloutArms = angularPath([
  [.17, ...streamline],
  [.29, -.92, .41,-1.38,-.05,-1.55, -.1],
  [.38,-2.31, .34,-2.65,-.15,-2.78,-.11],
  [.46, -PI,  .1,  -PI,    0,  -PI,    0],
  [.52, -PI,  .1,  -PI,    0,  -PI,    0],
  [.59,-2.97, .32, -1.3,-.22,-1.19,-.17],
  [.65,-2.09, .43, -.12,-.65,  .09,-.31],
  [.71, -.78, .19,  .23,-.49,  .25,-.23],
  [.77, ...streamline],
])

// Thigh, shin and foot pitch (relative to -x) and spread. Draw the heels
// in first. Dorsiflex and turn the toes out before the shins sweep back;
// point the toes again as the ankles close. The knees stay inside the feet.
const legSweep = angularPath([
  [.33,       0,-.04,     0,-.05, .21,-.01],
  [.43,     .35, .07,  -.47,-.09, .02, .08],
  [.5,       .7, .17,  -1.2, .03, .08, .62],
  [br.kick, .75, .19, -1.49, .29, .09, .96],
  [br.spread,.44, .16, -.79, .59, .48, .88],
  [.68,     .14, .06,  -.15, .38, .61, .45],
  [br.glide,  0,-.04,     0,-.05, .21,-.01],
])

export function pose(stroke, phase, stream, kick, tuck = 0, controls = {}, motion = {}) {
  const fly = stroke === "Butterfly",
    breast = stroke === "Breaststroke",
    back = stroke === "Backstroke";
  const alt = !fly && !breast;
  const p = phase - Math.floor(phase),
    c = tau * p,
    surface = 1 - stream;
  const raise = breast
    ? breastRise(p)
    : fly
      ? pulse(p, 0.15, 0.38, 0.64)
      : 0;
  const shoulderRoll = alt ? rollSign(stroke)*(controls.shoulderRoll??30)*PI/180*cos(c)*surface : 0
  const hipRoll = alt ? rollSign(stroke)*(controls.hipRoll??12)*PI/180*cos(c-(controls.hipLag??0)*tau/100)*surface : 0
  const beat = motion.beat ?? 1
  const load = motion.load ?? 0
  const torso = mix(((breast ? .295 : .27) * raise - (fly ? .066*cos(c) : 0)) * surface +
    .026 * sin(kick) * stream * beat, back ? -1.38 : -.62, load)
  const arms = breast && (motion.pullPhase != null ? pulloutArms(motion.pullPhase) : breastArms(p))
  const legs = breast && legSweep(p)
  const exit = breast && motion.exitKick ? legSweep(motion.exitKick) : [0, 0, 0, 0, .21, 0]
  const close = smooth((motion.exitKick ?? 0) / .33)
  const j = [];
  // Pivot the neck instead of lengthening the head mesh during a breath.
  j[0] = breast
    ? bone([.45, .01, 0], Math.hypot(.22, .025),
        Math.atan2(.025, .22) + surface * (.28 * raise - .1 * pulse(p, .43, .59, .82)), 0)
    : [0.67, 0.035 + 0.09 * raise * surface, 0];
  for (let i = 0; i < 2; i++) {
    const sign = i ? 1 : -1;
    const q = (p + (alt ? i * 0.5 : 0)) % 1;
    const sweep = tau * q;
    const shoulder = (j[1 + i] = [0.45, 0.01, 0.185 * sign]);
    let arm, fore, lateral, foreSide, hand, handSide;
    if (breast) {
      [arm, lateral, fore, foreSide, hand, handSide] = arms
      // The surface keys describe the arm relative to the water, not the
      // rising chest. The submerged pull follows the body through entry.
      if (motion.pullPhase == null) {
        arm -= torso
        fore -= torso
        hand -= torso
      }
    } else if (back) {
      // Supine roll reverses the local water normal. Keep the catch below
      // the surface, then recover with a near-straight elbow above it.
      const catchBend = pulse(q, .015, .24, .49)
      arm = sweep - .48 * catchBend
      fore = sweep + .51 * catchBend
      lateral = .10 + .56 * catchBend
      foreSide = .08 - .32 * catchBend
    } else {
      const pull = pulse(q, 0.02, 0.28, 0.52);
      const recovery = pulse(q, 0.48, 0.72, 0.99);
      arm = -sweep + .70 * pull - (fly ? .06 : .31) * recovery;
      fore = -sweep - .53 * pull + (fly ? .09 : 1.31) * recovery;
      lateral = (fly ? 1.29 : .52) * recovery + .33 * pull;
      foreSide = fly ? 1.23 * recovery - .16 * pull : .15 * recovery - .16
    }
    const extension = breast && motion.pullPhase != null ? 1 : surface
    const elbow = j[3+i] = surfaceBone(shoulder,.318,arm,sign*lateral,0,extension,sign)
    const wrist = j[5+i] = surfaceBone(elbow,.266,fore,sign*foreSide,sign*-.36,extension,sign)
    j[13+i] = surfaceBone(wrist,.153,hand ?? fore+(back?.08:-.1),sign*(handSide ?? foreSide),sign*-.32,extension,sign)
    if (load > 0) {
      // Fold toward the block or reach up to the backstroke grips.
      j[3+i] = bone(shoulder,.318,(back ? -1.42 : -1.55)*load,0)
      j[5+i] = bone(j[3+i],.266,(back ? -2.28 : -1.74)*load,-sign*.36*(1-load))
      j[13+i] = bone(j[5+i],.153,(back ? -1.95 : -2.0)*load,-sign*.32*(1-load))
    }
    const hip = (j[7 + i] = [0, 0, 0.091 * sign]);
    let thigh, shin, spread, whip, toePitch, toeSpread;
    if (breast) {
      [thigh, spread, shin, whip, toePitch, toeSpread] = legs
    } else {
      const k = (fly ? 2 : (controls.beats??6)/2) * c + (fly ? 1.24 : i * PI);
      thigh = 0.18 * sin(k);
      shin = 0.29 * sin(k - 0.85) - 0.18;
      spread = 0;
      whip = 0;
    }
    const [lift, apart, flex, turn] = exit
    thigh = mix(mix(thigh, .18 * sin(kick)*beat + lift, stream), 1.96, tuck);
    shin = mix(mix(shin, (.32*sin(kick-.75)-.15)*beat + flex, stream), -.47, tuck);
    thigh = mix(thigh, back ? 1.32 : 2.07 - i*.21, load)
    shin = mix(shin, back ? -.76 : .92 + i*.22, load)
    const splay = mix(spread, apart * close, stream)
    const foot = mix(whip, turn * close, stream)
    const knee = (j[9 + i] = bone(
      hip,
      0.447,
      PI + thigh,
      sign * splay,
    ));
    const ankle = (j[11 + i] = bone(
      knee,
      0.423,
      PI + shin,
      sign * foot,
    ));
    const toes = breast ? shin + mix(toePitch - legs[2], exit[4] - flex, stream) : shin + .21 - .8*foot
    j[15+i] = bone(ankle,.183,PI + mix(toes,back ? -.16 : .46,load),
      sign * (breast ? mix(toeSpread, exit[5] * close, stream) : foot))
  }
  return j.map((v, i) => {
    const upper = i < 7 || i === 13 || i === 14;
    return roll(
      pitch(v, upper ? torso : 0),
      (upper ? shoulderRoll : hipRoll) + (back ? PI : 0),
    );
  });
}
// Synthetic time allocations, normalized to preserve the chosen finish.
export function planWalls({ course, distance, seconds, plan }) {
  const n = distance / course;
  const weights = Array.from({ length: n }, (_, i) => {
    const x = i / Math.max(1, n - 1);
    if (plan === "fast") return 0.97 + 0.06 * x;
    if (plan === "build") return 1.03 - 0.06 * x;
    if (plan === "close") return 1 - 0.08 * Math.exp(-6 * (1 - x));
    return 1;
  });
  const sum = weights.reduce((s, w) => s + w, 0);
  const walls = [0];
  for (const w of weights) walls.push(walls.at(-1) + (seconds * w) / sum);
  walls[n] = seconds;
  return walls;
}
const distanceFraction=p=>p+0.055*(1-Math.exp(-8*p))*(1-p)
export function breakoutFraction(target){
  let a=0,b=1
  for(let i=0;i<25;i++){
    const mid=(a+b)/2
    if(distanceFraction(mid)<target)a=mid
    else b=mid
  }
  return (a+b)/2
}
export function raceAt(cfg, time) {
  const { course, distance, stroke, seconds, tempo, breakout } = cfg;
  const laps = distance / course;
  const t = Math.min(seconds, Math.max(0, time));
  const walls = cfg.walls ?? planWalls(cfg);
  const lap = Math.min(
    laps - 1,
    walls.findLastIndex((w) => w <= t + 1e-10),
  );
  const duration = walls[lap + 1] - walls[lap];
  const local = Math.max(0, t - walls[lap]),
    remain = duration - local;
  const style = discipline(stroke, lap, laps);
  const last = lap === laps - 1,
    reverse = lap % 2 === 1;
  const launch = lap === 0 ? Math.min(0.7, duration * 0.08) : 0;
  const progress = clamp((local - launch) / (duration - launch));
  // Fast push-off decays towards cruise speed. This is a timing illustration.
  const d =
    course *
    distanceFraction(progress);
  const breast = style === 'Breaststroke'
  const underwater = 1 - smooth((d - breakout + (breast ? 2.4 : 1.2)) / 2.4);
  const enter = last ? 0 : smooth((1.6 - remain) / 1.6);
  const leave = lap === 0 ? 0 : 1 - smooth(local / 1.05);
  // A change of stroke uses a hand touch. Continuous crawl and backstroke
  // lengths turn end over end and push off on the back.
  const prior = lap ? discipline(stroke, lap - 1, laps) : style;
  const next = last ? style : discipline(stroke,lap+1,laps);
  const flips = style === "Freestyle" || style === "Backstroke";
  const flipIn = flips && next===style && !last;
  const flipOut = flips && prior===style && lap>0;
  const somersault = flipIn ? smooth((1.16-remain)/1.16) : 0;
  const push = flipOut ? 1-smooth(local/.58) : 0;
  const pivot = lap>0 && !flipOut ? 1-smooth(local/1.22) : 0;
  const tuck = flipIn ? .49*somersault + .51*pulse(somersault,0,.56,1) : 0;
  const fold=tuck+.49*push+.8*pulse(pivot,0,.56,1);
  const back = style === 'Backstroke'
  const load = lap ? 0 : 1-smooth((local-.04)/(launch-.04))
  const dive = lap ? 0 : 1 - smooth((local-launch)/(back ? .92 : 1.18))
  const cruiseStart =
    launch + (duration - launch) * breakoutFraction(breakout / course);
  // A short distance can put the model at the surface before the arms have
  // unfolded. Finish the transition there, keeping the breakout clock intact.
  const armStart = Math.max(cruiseStart, (lap ? .54 : launch) + .82)
  const cruiseEnd = duration - (last ? 0.75 : 1.6);
  const cycles = Math.max(
    1,
    Math.round(((cruiseEnd - armStart) * rates[style] * tempo) / 60),
  );
  const phase =
    clamp((local - armStart) / (cruiseEnd - armStart)) * cycles;
  // A quiet entry/glide precedes either one breaststroke pullout or dolphin
  // kicking. A compressed demo length still has to return to streamline.
  const glideEnd = Math.min(lap ? 1.05 : 1.52, cruiseStart*.54)
  const u = clamp((local-glideEnd) / (cruiseStart-glideEnd))
  // Do not compress a full pullout into a few frames. The short option is
  // deliberately a simplified glide rather than a technical demonstration.
  const shortGlide = breast && cruiseStart-glideEnd < 1.85
  const beat = shortGlide ? 0 : breast ? pulse(u, .025, .18, .34)
    : smooth((local-glideEnd)/.36) * (1-smooth((local-cruiseStart+.5)/.5))
  const kick = breast ? tau * clamp((u-.025)/.315) : tau * (cfg.underwaterHz??2) * (local-glideEnd)
  const pullout = breast && !shortGlide ? smooth((u-.17)/.29)*(1-smooth((u-.52)/.25)) : 0
  const unfold = breast && !shortGlide ? Math.min(.65, (cruiseStart-glideEnd)*.23) : .82
  const stream = Math.max(
    1 - smooth(1 + (local - armStart) / unfold),
    enter,
    last ? smooth((0.75 - remain) / 0.75) : 0,
  );
  const blend = Math.max(stream,pivot,push)
  const exitKick = breast && !shortGlide && u < 1 ? clamp(u - .21) : 0
  const path = pose(style, phase, blend, kick, fold,cfg, {
    load, beat, exitKick, pullPhase: pullout > 0 ? u : null,
  });
  // One connected lift and return per breaststroke cycle. The surface
  // transition ends at breakout so the first breath has the full rise.
  const p = phase % 1
  const bob = breast ? .024 * breastRise(p) - .019 * pulse(p, .45, .61, br.glide)
    : .037 * sin(phase * 4 * PI)
  const waterDepth =
    -0.16 -
    0.63 * underwater * smooth(d / 3) +
    dive * (back ? .51 : 1.06) -
    0.32 * fold +
    bob * (1 - stream);
  const heading = (reverse ? PI : 0) - PI * pivot;
  const tilt = -(back ? .36 : .48) * sin(PI * dive) - PI * somersault;
  // Roll the incoming backstroke onto the front before the flip. On exit,
  // undo the inverted pose progressively for crawl.
  const turnRoll = style==="Backstroke" && flipIn ? -PI*smooth((1.6-remain)/.68) : 0;
  const axial = turnRoll + (flipOut && style==="Freestyle" ? PI*leave : 0)
    + pivot*PI*((prior==="Backstroke"?1:0)-(style==="Backstroke"?1:0));
  const orient = v => yaw(pitch(roll(v, axial), tilt), heading)
  const joints = path.map(v => [...orient(v),1])
  const depth = mix(waterDepth, (back ? -.17 : .75) - joints[15][1], load)
  // The head stays steady in backstroke. A single model breathing pattern
  // turns toward the recovering side on alternating freestyle cycles.
  const breath = style === 'Freestyle' ? pulse(phase%2,.44,.64,.87)*(1-blend) : 0
  const headAxis = orient(roll([0,0,1], (back ? PI : 0) - 1.24*breath))
  // Side references set twist independently of the wrist→fingertip and
  // ankle→toe landmarks. Fingers cup inward; soles turn back for the press.
  const axes = turn => [-1, 1].map(sign => orient([0, sign * sin(turn), cos(turn)]))
  const soleTurn = q => .98 * pulse(q, .43, .57, .72)
  const limbAxes = breast ? {
    hand: axes((.46 * pulse(p, 0, .16, .26) - .72 * pulse(p, .24, .37, .51)) * (1 - blend)),
    foot: axes(mix(soleTurn(p), soleTurn(exitKick), blend)),
  } : undefined
  // Use the farthest distal landmark as the contact limit. Race distance is
  // an independent timing coordinate, not a proxy for pelvis position.
  const extent = sign=>Math.max(...joints.map(j=>j[0]*sign))
  const dir=reverse?-1:1
  const arriving=extent(dir),departing=extent(-dir)
  const offsetIn=flipIn ? .66:1.14,offsetOut=flipOut ? .66:1.14
  const nominal=mix(offsetOut,course-offsetIn,d/course)
  const center=Math.max(departing,Math.min(course-arriving,
    nominal+(departing-offsetOut)*leave+(offsetIn-arriving)*(last?smooth(1-remain):enter)))
  const x=dir*(mix(center,departing,load)-course/2)
  const stage =
    pullout > 0.04
      ? "Pullout"
      : t === seconds
        ? "Finish"
        : local < launch
          ? "Start"
          : enter + leave > 0.03
            ? "Turn"
            : dive > 0.02
              ? "Entry"
              : d < breakout
                ? "Underwater"
                : last && remain < 0.7
                  ? "Reach"
                  : "Surface";
  const detail = stage === 'Start' ? (back ? 'Wall start' : 'Block start')
    : stage === 'Entry' ? (back ? 'Arch and enter' : 'Hands lead entry')
    : stage === 'Turn' ? (flipIn && enter ? 'Somersault' : flipOut && leave ? 'Push and streamline' : 'Open turn')
    : stage === 'Finish' || stage === 'Reach' ? 'Reach to wall'
    : local < cruiseStart ? (
      shortGlide ? 'Short glide · pullout omitted'
        : u === 0 ? 'Streamline glide'
        : !breast ? 'Underwater dolphin'
        : u < .34 ? 'Single dolphin kick'
        : u < .52 ? 'Pull down to thighs'
        : u < .75 ? 'Hands recover under chest'
        : u < .9 ? 'Breaststroke kick' : 'Glide into breakout'
    ) : local < armStart ? 'Breakout reach' : strokeCue(style, phase)
  return {
    t,
    lap: lap + 1,
    style,
    stage,
    detail,
    headAxis,
    limbAxes,
    phase,
    cycles,
    shoulderRoll:(style==='Freestyle'||back)?rollSign(style)*(cfg.shoulderRoll??30)*cos(tau*phase)*(1-blend):0,
    hipRoll:(style==='Freestyle'||back)?rollSign(style)*(cfg.hipRoll??12)*cos(tau*(phase-(cfg.hipLag??0)/100))*(1-blend):0,
    cadence:60*cycles/(cruiseEnd-armStart),
    surfaceStart:walls[lap]+cruiseStart,
    meters: lap * course + d,
    x,
    depth,
    joints,
  };
}

function strokeCue(style, phase) {
  const p = phase % 1
  if (style === 'Breaststroke')
    return p < br.catch ? 'Outsweep' : p < br.insweep ? 'Catch' :
      p < br.reach ? 'Insweep' : p < br.kick ? 'Reach forward' : p < br.glide ? 'Whip kick' : 'Glide'
  if (style === 'Butterfly')
    return p < .14 ? 'Entry kick' : p < .4 ? 'Paired catch and pull' : p < .57 ? 'Exit kick' : 'Wide recovery'
  const side = p < .5 ? 'Left' : 'Right'
  return side + (p % .5 < .15 ? ' catch' : p % .5 < .37 ? ' pull' : ' push')
}
