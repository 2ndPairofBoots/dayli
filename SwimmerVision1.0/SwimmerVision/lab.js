import audit from "./pose-audit.json";
import { nationals } from "./nationals.js";
import { cyclesFor, atPhase } from "./strokes.js";
import { viewport } from "./rig.js";
import poses from "./inspection.json";
import checks from "./joint-checks.json";
import { comparison, jointAgreement, imageEstimate } from "./breaststroke-reference.js";
import { compute } from "./metrics.js";
import { reviewTiming, filmReference, paceAt, raceClock, prepareProjection } from "./pace-line.js";
import "./stroke-desk.css";
const $ = (id) => document.getElementById(id);
const data = nationals(),
  cycles = cyclesFor(data);
const metrics = compute(data), { laps } = metrics;
const pace = filmReference(reviewTiming(data,metrics,prepareProjection(data)),data);
const compare = comparison($("finalists"), "A · proxy");
const overhead = Object.fromEntries(Object.entries(checks).filter(([k]) => poses[k]));
const raw = jointAgreement(overhead), refined = jointAgreement(overhead, true);
$("agreement").textContent =
  `Within 10 source pixels: ${refined.matched}/${refined.total} refined · ${raw.matched}/${raw.total} single pass. ` +
  "Four nearby overhead frames used during development, one reviewer. Not an independent accuracy test or a 3D score.";
const estimate = (k,r) => imageEstimate(r, $("refine").checked && screened[k] != null);
$("sampleInfo").textContent =
  "One race · " + cycles.length + " cap-peak intervals · " +
  cycles.filter(c => c.kick != null).length + " with a leg-spread marker · " +
  cycles.filter(c => Number.isFinite(c.d)).length + " with a distance estimate. " +
  "These are timing proxies. A cap peak can fall at a different instant from hand entry.";
let available = false;
function footage(canvas) {
  const ctx = canvas.getContext("2d");
  const video = document.createElement("video");
  video.muted = true;
  video.preload = "auto";
  let index;
  function blank(label) {
    delete canvas.dataset.frame;
    canvas.setAttribute("aria-label", label);
    ctx.fillStyle = "#06111c";
    ctx.fillRect(0, 0, 704, 396);
    ctx.fillStyle = "#abc1d6";
    ctx.font = "19px system-ui";
    ctx.fillText(label, 24, 200);
  }
  video.onerror = () => {
    blank("Video unavailable");
    $("notice").textContent = "Source frame unavailable. Check the local recording and reload before comparing positions.";
  };
  video.onseeked = () => {
    if (!Number.isInteger(index) || video.seeking) return;
    if (Math.floor(video.currentTime * 30) !== index) {
      seek(index);
      return;
    }
    const f = data.frames[index],
      point = f.head || f.focus;
    if (!point) return blank("No position for this frame");
    const top = index >= 2096 && index < 2796;
    const width = top
        ? 160
        : Math.min(920, Math.max(370, (f.radius || 0.03) * 720 * 21));
    const height = (width * 9) / 16;
    const offset = top ? (index < 2348 ? 28 : -28) : 0;
    const x = Math.max(0, Math.min(1280 - width, 1280 * point[0] + offset - width / 2));
    const y = Math.max(0, Math.min(720 - height, 720 * point[1] - height / 2));
    ctx.drawImage(video, x, y, width, height, 0, 0, 704, 396);
    if (canvas.id === "still" && $("marks").checked) {
      const dot = ([u,v], ref) => {
        ctx.beginPath();
        ctx.arc((u-x)*704/width, (v-y)*396/height, ref ? 9 : 5, 0, 2*Math.PI);
        ctx.strokeStyle = "#001629";
        ctx.lineWidth = ref ? 6 : 3;
        ctx.stroke();
        ctx.lineWidth = 3;
        ctx.strokeStyle = "#67ffe7";
        ctx.fillStyle = "#ffaf45";
        if (ref) ctx.stroke();
        else ctx.fill();
      };
      for (const r of overhead[index]?.readings ?? []) {
        dot(r.target, true);
        const xy = estimate(index,r);
        if (xy) dot(xy, false);
      }
    }
    canvas.dataset.frame = index;
    canvas.setAttribute("aria-label", "Frame " + index + (f.head ? " · cap crop" : " · estimated lane crop"));
  };
  function seek(k) {
    index = k;
    if (!available) return blank("Local footage unavailable");
    if (!video.src) {
      video.src = data.url;
      video.onloadedmetadata = () => seek(index);
    }
    if (video.readyState >= 1) video.currentTime = (k + 0.25) / 30;
  }
  return seek;
}
const panels = [2128, 2516].map((start, i) => {
  const card = document.createElement("article");
  card.innerHTML =
    '<strong class="cycleLetter">' + (i ? "B" : "A") + '</strong><select aria-label="Cycle ' +
    (i + 1) +
    '"></select><canvas width="704" height="396"></canvas><div class="phaseRail" aria-hidden="true"><i></i></div><output></output><div class="row"><a></a><button>Jump to kick</button></div><p></p>';
  $("pair").append(card);
  const menu = card.querySelector("select"),
    link = card.querySelector("a"),
    kick = card.querySelector("button"),
    seek = footage(card.querySelector("canvas"));
  for (const c of cycles)
    menu.add(
      new Option(
        "Length " +
          c.lap +
          " · F" +
          c.a +
          "–" +
          c.b +
          " · " +
          c.shot +
          (c.kick ? " · kick" : ""),
        c.a,
      ),
    );
  menu.value = start;
  menu.onchange = refresh;
  return () => {
    const c = cycles.find((c) => c.a === +menu.value);
    const k = atPhase(c, +$("phase").value);
    const rail = card.querySelector(".phaseRail");
    rail.style.setProperty("--at", 100*(k-c.a)/(c.b-c.a) + "%");
    rail.firstChild.hidden = c.kick == null;
    rail.firstChild.style.left = c.phase + "%";
    const reading = paceAt(pace,raceClock(data,metrics,k));
    const measured = ["cap","rope"].includes(reading?.source);
    const pos = measured ? reading.distance : data.frames[k].d;
    const where = Number.isFinite(pos) ? ` · ≈${pos.toFixed(2)} m` : "";
    const speed = measured && Number.isFinite(reading.speed) ? ` · ${reading.speed.toFixed(2)} m/s` : "";
    const timing = c.kick == null ? "No kick marker" : k === c.kick ? "Leg spread" :
      `${(Math.abs(k-c.kick)/30).toFixed(2)} s ${k < c.kick ? "to" : "after"} leg spread`;
    card.querySelector("output").textContent =
      `+${((k-c.a)/30).toFixed(2)} / ${c.seconds.toFixed(2)} s${where}${speed} · ${timing}`;
    if (available) link.href = "/?frame=" + k;
    else link.removeAttribute("href");
    link.textContent = "Frame " + k + (available ? " ↗" : " · video unavailable");
    const mirror = $("align").checked && c.lap % 2 === 0;
    card.querySelector("canvas").style.transform = mirror ? "scaleX(-1)" : "";
    if (mirror) link.textContent += " · mirrored";
    seek(k);
    kick.hidden = !c.kick;
    kick.onclick = () => {
      $("phase").value = Math.round(c.phase);
      refresh();
    };
    card.querySelector("p").textContent = [
      c.cpm.toFixed(1) + " cycles/min",
      c.d
        ? "Rope scale estimate " + c.d.toFixed(2) +
          " m (" +
          c.low.toFixed(2) +
          "–" +
          c.high.toFixed(2) +
          " m placement sensitivity) · cycle mean " +
          c.speed.toFixed(2) +
          " m/s"
        : "No distance scale",
    ].join(" · ");
    return c;
  };
});
let referenceCycle;
function refresh() {
  $("phaseTitle").textContent = $("phase").value + "% phase";
  $("phase").setAttribute("aria-valuetext", $("phaseTitle").textContent);
  const [a, b] = panels.map((fn) => fn());
  if (a !== referenceCycle) {
    referenceCycle = a;
    const lap = laps[a.lap-1];
    compare({lap:a.lap, seconds:lap?.seconds, rate:a.cpm, breakout:lap?.breakDistance});
  }
  for (const bar of document.querySelectorAll("#lengths button")) {
    const mark = (bar.dataset.frame == a.a ? "A" : "") + (bar.dataset.frame == b.a ? "B" : "");
    bar.dataset.selection = mark;
    bar.setAttribute("aria-label", bar.title + (mark ? " · " + mark : ""));
  }
  const { delta, cue } = cycleComparison(a, b);
  $("delta").textContent = delta;
  $("reviewCue").textContent = cue;
}
$("phase").oninput = refresh;
for (const [id, n] of [
  ["next", 2],
  ["prev", -2],
])
  $(id).onclick = () => {
    $("phase").value = +$("phase").value + n;
    refresh();
  };
const still = footage($("still"));
let view;
// Compare only compatible observations. Distance ranges reflect independent
// endpoint perturbations, never a statistical confidence interval.
function cycleComparison(a, b) {
  if (a.a === b.a) return {
    delta: "Both views show the same cycle.",
    cue: "Choose another cycle in A or B to compare timing.",
  };
  const sameView = a.shot === b.shot;
  const signed = n => (n > 0 ? "+" : "") + n.toFixed(1);
  const delta = ["B minus A · rate proxy " + signed(b.cpm-a.cpm) + " cycles/min"];
  if (sameView && a.kick != null && b.kick != null)
    delta.push("leg-spread timing " + signed(b.phase-a.phase) + " percentage points");
  const scaled = sameView && [a.d,b.d,a.low,b.low,a.high,b.high].every(Number.isFinite);
  const overlap = scaled && a.low <= b.high && b.low <= a.high;
  if (scaled && !overlap) delta.push("estimated change " + signed(b.d-a.d) + " m per cycle");
  return {
    delta: delta.join(" · "),
    cue: !sameView
      ? "Different camera shots. Check cap peaks in each clip. Distance and kick comparisons are withheld."
      : overlap
        ? "Distance sensitivity ranges overlap. Review the rope markers before interpreting a difference."
        : a.kick != null && b.kick != null
          ? "Jump to each leg-spread marker. Compare timing at the same cycle phase. Two cycles cannot establish a trend."
          : "Step through both cap peaks. An absent marker cannot establish that the swimmer missed a kick.",
  };
}

function screenInspection(poses, passed) {
  return Object.fromEntries(Object.entries(poses)
    .filter(([k]) => passed.includes(+k) && +k !== 2493)
    .map(([k, points]) => [k, points.map(([x,y,,score]) =>
      [x,y,score].every(Number.isFinite) && score >= .8 && score <= 1 ? [x,y,score] : null
    )]));
}
const passed = audit.flatMap((shot) => shot.passed);
const screened = screenInspection(poses, passed);
const scanned = audit.reduce((sum, s) => sum + s.attempted, 0);
const candidates = audit.reduce((sum, s) => sum + s.candidates, 0);
const retained = passed.filter((i) => poses[i]).length;
$("screenInfo").textContent =
  "Of " +
  scanned +
  " cap observations screened, " +
  candidates +
  " returned pose candidates. " +
  passed.length +
  " passed the per-frame confidence and geometry checks, including " +
  retained +
  " overhead frames. This is screening coverage across " + data.frames.length +
  " indexed frames, including pre-race footage. Occlusion, cuts and missing detections prevent continuous reconstruction. The gallery also contains two rejected examples.";
for (const shot of audit) {
  const row = document.createElement("p");
  row.textContent =
    shot.shot +
    " · " +
    shot.attempted +
    " screened · " +
    shot.candidates +
    " candidates · " +
    shot.passed.length +
    " passed ";
  for (const k of shot.passed) {
    const a = document.createElement("a");
    a.textContent = " F" + k + " ↗ ";
    a.href = "/?frame=" + k;
    row.append(a);
  }
  $("shotList").append(row);
}
function inspect() {
  const k = +$("pick").value,
    joints = poses[k];
  const readings = overhead[k]?.readings;
  $("marks").disabled = !readings;
  $("refine").disabled = !readings || !screened[k];
  $("estimateLabel").textContent = !readings ? "No comparison" :
    $("refine").checked && screened[k] ? "Refined ●" : "Single pass ●";
  $("jointErrors").textContent = readings ? readings.map(r => {
    const p = estimate(k,r);
    return `${r.joint} ${p ? Math.hypot(r.target[0]-p[0],r.target[1]-p[1]).toFixed(1)+" px" : "—"}`;
  }).join(" · ") : "No reviewer marks on this frame.";
  $("caution").textContent =
    k === 2493
      ? "Hand placement disagrees with the overhead image. Treat this pose as an example of model error."
      : !passed.includes(k)
        ? "Rejected by the limb-length check. Displayed for review only."
        : "Do not infer asymmetry from these estimates.";
  still(k);
  if (available) $("open").href = "/?frame=" + k;
  else $("open").removeAttribute("href");
  $("open").textContent = available ? "Open full frame " + k + " ↗" : "Source video unavailable";
  if (view)
    view.update([{ joints }], 0, {
      avatar: $("body").checked,
      skeleton: true,
      confidence: true,
      trail: false,
    });
  const supported = screened[k]?.filter(Boolean).length ?? 0;
  $("angles").textContent = "Frame " + k + " · " + supported + "/" + joints.length +
    " estimated points retained for 2D review. Joint angles and depth withheld.";
}
for (const k of Object.keys(poses))
  $("pick").add(
    new Option(
      (screened[k] ? "Frame " : "Rejected frame ") +
        k +
        " · " +
        (k / 30).toFixed(2) +
        " s",
      k,
    ),
  );
$("pick").value = 2496;
$("pick").onchange = $("body").onchange = $("marks").onchange = $("refine").onchange = inspect;
$("reset").onclick = () => view?.preset("Side");
$("exportPose").href = URL.createObjectURL(
  new Blob(
    [
      JSON.stringify({
        description:
          "Unvalidated single-camera estimates. Hip-relative model x, y, score. Null marks score below 0.8. Depth and joint angles withheld.",
        source: "Maddy Huggins · 2026 Nationals 200 m breaststroke · lane 6 · overhead broadcast",
        sample: { screened: scanned, candidates, passed: passed.length, gallery: Object.keys(poses).length, exported: Object.keys(screened).length },
        rejectedFrames: Object.keys(poses)
          .filter((k) => !screened[k])
          .map(Number),
        warning:
          "Pose 2493 has a visible hand placement error. No pose validated against multi-view data.",
        landmarks: [
          "nose",
          "left shoulder",
          "right shoulder",
          "left elbow",
          "right elbow",
          "left wrist",
          "right wrist",
          "left hip",
          "right hip",
          "left knee",
          "right knee",
          "left ankle",
          "right ankle",
          "left index",
          "right index",
          "left foot",
          "right foot",
        ],
        fps: 30,
        poses: screened,
      }),
    ],
    { type: "application/json" },
  ),
);
$("align").onchange = refresh;
for (let lap = 1; lap <= 4; lap++) {
  const items = cycles.filter((c) => c.lap === lap);
  const rate =
    (items.length * 60) / items.reduce((sum, c) => sum + c.seconds, 0);
  const chart = document.createElement("article");
  chart.style.flex = "1 1 200px";
  const bars = document.createElement("div");
  bars.style.cssText = "height:78px;display:flex;align-items:end;gap:3px";
  const title = document.createElement("b");
  title.textContent = lap * 50 + " m · proxy " + rate.toFixed(1) + " cycles/min";
  for (const c of items) {
    const btn = document.createElement("button");
    btn.style.cssText =
      "padding:0;border:0;flex:1;border-radius:3px;background:" +
      (c.kick ? "#55efcc" : "#659bec") +
      ";height:" +
      c.cpm * 1.3 +
      "px";
    btn.title = "Frame " + c.a + " · " + c.cpm.toFixed(1) + " cycles/min";
    btn.dataset.frame = c.a;
    btn.dataset.kick = c.kick ? "yes" : "no";
    btn.title += c.kick ? " · Kick marked" : " · Kick unmarked";
    btn.onclick = () => {
      document.querySelectorAll("#pair select")[+$("cycleTarget").value].value = c.a;
      refresh();
    };
    bars.append(btn);
  }
  const note = document.createElement("small");
  note.textContent =
    items.length +
    " cycles · " +
    items.filter((c) => c.kick).length +
    " marked kicks";
  chart.append(title, bars, note);
  $("lengths").append(chart);
}
async function start() {
  try {
    const result = await fetch("/api/nationals");
    available = result.ok && (await result.json()).available === true;
  } catch {}
  $("notice").textContent = available
    ? "Verified local broadcast · 30 frames/s · each frame spans about 33 ms"
    : "Local broadcast unavailable. Restore the matched file and reload for video. Saved annotations and model estimates remain visible.";
  for (const a of $("shotList").querySelectorAll("a")) {
    if (!available) a.removeAttribute("href");
  }
  refresh();
  try {
    view = viewport($("model"));
    view.preset("Side");
  } catch {
    $("model").replaceWith("3D rendering unavailable");
  }
  inspect();
}
start();
