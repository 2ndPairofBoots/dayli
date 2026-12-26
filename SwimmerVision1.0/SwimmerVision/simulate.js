import {sandbox,parameters} from "./sandbox.js";
import * as T from "three";
import { jointReview } from "./joint-review.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { coords, rig, glb } from "./rig.js";
import { raceAt, discipline, planWalls } from "./technique.js";
import { comparison } from "./breaststroke-reference.js";
import "./stroke-desk.css";
const $ = (id) => document.getElementById(id);
const query = new URLSearchParams(location.search);
const canvas = $("scene"),
  scene = new T.Scene(),
  camera = new T.PerspectiveCamera(41, 2, 0.035, 220);
const body = rig(),
  renderer = new T.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(2, devicePixelRatio));
const controls = new OrbitControls(camera, canvas);
controls.enablePan = false;
controls.minDistance = 1.25;
controls.maxDistance = 100;
scene.background = new T.Color("#082c43");
scene.fog = new T.FogExp2(0x125876, 0.035);
const sun = new T.DirectionalLight(0xfff9ea, 2.1);
sun.position.set(3, 6, 3);
const fill = new T.DirectionalLight(0x8ae6ff, 1.4);
fill.position.set(-1, 2, -4);
scene.add(
  body.group,
  new T.HemisphereLight(0xe8faff, 0x519ab6, 1.65),
  sun,
  fill,
);
const jointGroup = new T.Group();
const dot = new T.SphereGeometry(0.026, 12, 10),
  line = new T.CylinderGeometry(0.008, 0.008, 1, 8);
const ink = new T.MeshBasicMaterial({ color: 0x19ffe5, depthTest: false });
const dots = Array.from({ length: 19 }, () => new T.Mesh(dot, ink));
const edges = [
  [0, 17],
  [1, 17],
  [2, 17],
  [17, 18],
  [7, 18],
  [8, 18],
];
for (let i = 0; i < 2; i++)
  for (const [a, b] of [
    [1, 3],
    [3, 5],
    [5, 13],
    [7, 9],
    [9, 11],
    [11, 15],
  ])
    edges.push([a + i, b + i]);
const links = edges.map(() => new T.Mesh(line, ink));
jointGroup.add(...dots, ...links);
jointGroup.children.forEach((o) => (o.renderOrder = 5));
scene.add(jointGroup);
const water = {
  elapsed: { value: 0 },
  swimmer: { value: new T.Vector3() },
};
const cameraRange = { value: 0 };
let previousBearing,
  film,
  pool,
  ends,
  config,
  time = 0,
  playing = false,
  last = 0,
  frame;
const vec = new T.Vector3(),
  up = new T.Vector3(0, 1, 0);
function makePool(length) {
  if (pool) {
    pool.traverse((o) => {
      o.geometry?.dispose();
      o.material?.dispose();
      o.dispose?.();
    });
    scene.remove(pool);
  }
  pool = new T.Group();
  scene.add(pool);
  ends = [-1, 1].map(sign => ({sign, meshes: []}));
  function box(size, xyz, color, end = false) {
    const obj = new T.Mesh(
      new T.BoxGeometry(...size),
      new T.MeshStandardMaterial({ color }),
    );
    obj.position.set(...xyz);
    if (end) ends[xyz[0] > 0 ? 1 : 0].meshes.push(obj);
    pool.add(obj);
    return obj;
  }
  const floor = box([length, 0.08, 17.5], [0, -2.54, 0], 0x388eb2);
  floor.material.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, water);
    shader.vertexShader =
      "varying vec3 pos;\n" +
      shader.vertexShader.replace(
        "#include <begin_vertex>",
        "#include <begin_vertex>\npos=position;",
      );
    shader.fragmentShader =
      "uniform float elapsed; uniform vec3 swimmer; varying vec3 pos;\n" +
      shader.fragmentShader.replace(
        "#include <color_fragment>",
        `
 #include <color_fragment>
 vec2 uvp=pos.xz*2.0;
 vec2 grid=abs(fract(uvp-.5)-.5)/max(fwidth(uvp),vec2(.005));
 float l=1.0-min(min(grid.x,grid.y),1.0);
 vec2 q=uvp + .14*sin(uvp.yx*2.+elapsed);
 float wave=sin(q.x*3.+sin(q.y*3.)+elapsed)+cos(q.y*4.7+sin(q.x*5.)-elapsed);
 vec2 d=(pos.xz-vec2(swimmer.x-.4,-.4))*vec2(.96,2.1);
 diffuseColor.rgb*=1.-.15*l+.24*pow(max(0.,1.-abs(wave)),4.)-.35*exp(-dot(d,d));
 `,
      );
  };
  for (let lane = -3; lane <= 3; lane++) {
    box([length - 2, 0.012, 0.19], [0, -2.49, 2.5 * lane], 0x13354a);
    for (const s of [-1, 1]) {
      box(
        [0.18, 0.014, 1],
        [(length / 2 - 1) * s, -2.487, lane * 2.5],
        0x13354a,
      );
      box([0.04, 2, 0.19], [(length / 2) * s, -1, lane * 2.5], 0x113955, true);
    }
  }
  for (const sign of [-1, 1]) {
    box([0.18, 2.62, 17.5], [(length / 2 + 0.09) * sign, -1.2, 0], 0x81bdce, true);
    box([0.75, 0.14, 0.58], [(length / 2 + 0.3) * sign, 0.68, 0], 0x3c6e8a, true);
    box([0.2, 0.57, 0.32], [(length / 2 + 0.33) * sign, 0.37, 0], 0xbfd8e5, true);
    box([.055,.045,.52], [(length/2-.03)*sign,.105,0], 0xcbe6ef, true);
    for (const z of [-.24,.24])
      box([.023,.52,.024],[(length/2-.03)*sign,.36,z],0xcbe6ef,true);
  }
  const count = length * 8,
    floats = new T.InstancedMesh(
      new T.CylinderGeometry(0.05, 0.05, 0.119, 10).rotateZ(Math.PI / 2),
      new T.MeshStandardMaterial(),
      count * 8,
    );
  const m = new T.Matrix4();
  for (let j = 0; j < 8; j++)
    for (let i = 0; i < count; i++) {
      const idx = j * count + i,
        x = (i + 0.5) / 8 - length / 2,
        z = (j - 3.5) * 2.5;
      floats.setMatrixAt(idx, m.makeTranslation(x, 0, z));
      floats.setColorAt(
        idx,
        new T.Color(
          Math.abs(x) > length / 2 - 5
            ? 0xf04f42
            : i % 40 < 3
              ? 0xffffff
              : j === 3 || j === 4
                ? 0xf5cb35
                : 0x1672b6,
        ),
      );
    }
  // Clip near-side ropes in close views so they never cover the athlete.
  floats.material.onBeforeCompile = (shader) => {
    shader.uniforms.cameraRange = cameraRange;
    shader.fragmentShader =
      "uniform float cameraRange;\n" +
      shader.fragmentShader.replace(
        "#include <clipping_planes_fragment>",
        "#include <clipping_planes_fragment>\nif(cameraRange < 10. && vViewPosition.z < cameraRange - .65) discard;",
      );
  };
  pool.add(floats);
  film = new T.Mesh(
    new T.PlaneGeometry(length, 17.5, length * 5, 88),
    new T.ShaderMaterial({
      uniforms: water,
      transparent: true,
      depthWrite: false,
      side: T.DoubleSide,
      vertexShader: `
        uniform float elapsed;
        uniform vec3 swimmer;
        varying vec2 surface;
        varying float wake;
        void main() {
          surface = position.xy;
          float astern = (swimmer.x - surface.x) * swimmer.y;
          float edge = abs(surface.y) - .38 * astern;
          wake = smoothstep(0., .55, astern) * exp(-.42 * max(astern,0.) - 3. * edge * edge + swimmer.z);
          float h = .009*sin(4.*surface.x+2.*surface.y-6.62*elapsed)
                  + .005*sin(8.*surface.y-8.86*elapsed) + .052*sin(10.*edge)*wake;
          gl_Position = projectionMatrix * modelViewMatrix * vec4(surface,h,1.);
        }
      `,
      fragmentShader: `
        uniform float elapsed;
        varying vec2 surface;
        varying float wake;
        void main() {
          vec2 p = surface * vec2(7., 19.);
          float light = sin(p.x+cos(p.y*.7+elapsed)) + cos(p.y+sin(p.x*.7-elapsed)+elapsed);
          float glint = pow(max(0., light*.5), 6.);
          gl_FragColor = vec4(mix(vec3(.04,.47,.7),vec3(.85,1.,1.),glint+wake*.35),.095+.18*glint+.15*wake);
          #include <colorspace_fragment>
        }
      `,
    }),
  );
  film.rotation.x = -Math.PI / 2;
  pool.add(film);
}
const compare = comparison($("finalists"), "Model");
let lastConfig, lastLap;
function liveStroke() {
  const {course, walls, breakout, distance, stroke} = config;
  const {lap, phase, cycles, surfaceStart, meters, cadence} = frame;
  const local = time - walls[lap-1];
  const traveled = meters - (lap-1)*course;
  $("studioRail").style.setProperty("--at", 100*traveled/course + "%");
  $("wallLeft").textContent = (course - traveled).toFixed(2) + " m";
  $("lapClock").textContent = local.toFixed(2) + " s";
  $("cycleNow").textContent = time < surfaceStart
    ? `${traveled.toFixed(1)} / ${breakout} m`
    : phase >= cycles ? `${cycles} cycles`
    : `Cycle ${Math.floor(phase)+1}/${cycles} · ${Math.floor((phase%1)*100)}%`;
  if (lastConfig === config && lastLap === lap) return;
  lastConfig = config;
  lastLap = lap;
  $("studioRail").firstChild.style.left = 100*breakout/course + "%";
  $("breakClock").textContent = `${(surfaceStart-walls[lap-1]).toFixed(2)} s · ${breakout} m`;
  $("strokeRate").textContent = cadence.toFixed(1) + " cycles/min";
  const eligible = stroke === "Breaststroke" && course === 50 && distance === 200;
  $("breastPreset").hidden = eligible;
  compare(eligible ? {lap, seconds:walls[lap]-walls[lap-1], rate:cadence, breakout} : null);
}
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
// Follow the same arc at the same race time regardless of frame rate or
// seek direction. Preserve any additional orbit the user has applied.
function bearing(mode) {
  const angle = { 'Head on': Math.atan2(3.4,.05), Underwater: Math.atan2(1.3,2.3),
    Chase: Math.atan2(-2.6,.78) }[mode] ?? 0
  if (reducedMotion.matches || !angle) return angle * (frame.lap % 2 ? 1 : -1)
  const start = config.walls[frame.lap-1], end = config.walls[frame.lap]
  const edge = Math.min(start ? time-start : Infinity, end < config.seconds ? end-time : Infinity)
  const u = Math.min(1,edge/1.18)
  return angle * (frame.lap % 2 ? 1 : -1) * (1.5*u - .5*u*u*u)
}
function view() {
  const mode = $("camera").value;
  previousBearing = bearing(mode)
  const offset = {
    Side: [0.18, 0.65, 1],
    "Head on": [0, -0.18, Math.hypot(3.4,.05)],
    "Pool floor": [0, -1.65, 1.1],
    Overhead: [0, 3.5, 0.001],
    Underwater: [0, -1.1, Math.hypot(1.3,2.3)],
    Chase: [0, 0.7, Math.hypot(2.6,.78)],
    "Full pool": [0, 1, 0.72],
  }[mode];
  controls.target.set(
    mode === "Full pool" ? 0 : frame.x,
    mode === "Full pool" ? 0 : frame.depth,
    0,
  );
  camera.position.set(...offset).applyAxisAngle(up, previousBearing);
  if (mode === "Full pool")
    camera.position.multiplyScalar(
      (config.course * 1.55) / Math.min(1.8, camera.aspect),
    );
  else if (mode !== "Head on" && mode !== "Chase")
    camera.position.setLength(Math.max(2.96, 4.15 / camera.aspect));
  if (mode === "Pool floor") {
    // Keep the whole body in view even when the swimmer dives deeply.
    const distance = camera.position.length();
    camera.position.y = Math.max(-2.38 - frame.depth, camera.position.y);
    camera.position.z = Math.sqrt(distance ** 2 - camera.position.y ** 2);
  }
  camera.position.add(controls.target);
  controls.update();
}
const drawJoints=jointReview(seek,()=>{if(config)draw()});
function draw() {
  frame = raceAt(config, time);
  drawJoints(config,frame);
  liveStroke();
  water.elapsed.value = time;
  water.swimmer.value.set(frame.x, frame.lap % 2 ? 1 : -1, Math.min(0, frame.depth) * 1.8);
  const points = coords(frame);
  body.update(points);
  body.group.position.set(frame.x, frame.depth, 0);
  jointGroup.visible = $("bones").checked;
  if (jointGroup.visible) {
    jointGroup.position.copy(body.group.position);
    dots.forEach((d, i) => d.position.copy(points[i]));
    links.forEach((o, i) => {
      const [a, b] = edges[i];
      vec.subVectors(points[b], points[a]);
      o.position.lerpVectors(points[a], points[b], 0.5);
      o.scale.y = vec.length();
      o.quaternion.setFromUnitVectors(up, vec.normalize());
    });
  }
  const full = $("camera").value === "Full pool";
  const nextBearing = bearing($("camera").value)
  if (previousBearing != null && previousBearing !== nextBearing) {
    camera.position.sub(controls.target).applyAxisAngle(up,nextBearing-previousBearing).add(controls.target)
  }
  previousBearing = nextBearing
  if (!full) {
    vec.subVectors(body.group.position, controls.target);
    camera.position.add(vec);
    controls.target.copy(body.group.position);
  }
  if (camera.position.y < -2.38) {
    const distance = camera.position.distanceTo(controls.target);
    const height = -2.38 - controls.target.y;
    vec.subVectors(camera.position,controls.target).setY(0);
    if (!vec.lengthSq()) vec.z = 1;
    vec.setLength(Math.sqrt(Math.max(0, distance ** 2 - height ** 2)));
    camera.position.copy(controls.target).add(vec).setY(-2.38);
  }
  scene.fog.density = full ? 0.008 : 0.095;
  controls.update();
  renderer.render(scene, camera);
  compareMotion(config,frame);
  $("readout").textContent = frame.style + " · " + frame.stage;
  $("motionCue").textContent = frame.detail;
  $("info").textContent =
    "Length " +
    frame.lap +
    " / " +
    config.distance / config.course +
    "   ·   " +
    frame.meters.toFixed(1) +
    " m";
  $("time").value = time;
  $("time").setAttribute("aria-valuetext", displayTime(time) + " · " + frame.style + " · " + frame.detail);
  $("clock").textContent =
    displayTime(time) + " / " + displayTime(config.seconds);
  for (const [i, b] of [...$("laps").children].entries())
    b.classList.toggle("active", i + 1 === frame.lap);
}
function displayTime(seconds) {
  const ticks = Math.round(seconds * 100);
  return Math.floor(ticks / 6000) + ":" + ((ticks % 6000) / 100).toFixed(2).padStart(5, "0");
}
function run(on) {
  playing = on;
  $("play").textContent = on ? "Pause" : "Play";
  last = performance.now();
}
function seek(t) {
  run(false);
  time = Math.max(0, Math.min(config.seconds, t));
  draw();
}
const compareMotion=sandbox(()=>config,()=>init());
$("experiments").ontoggle=draw;
function init(reset = false) {
  const course = +$("course").value,
    stroke = $("stroke").value;
  const distances =
    stroke === "Freestyle"
      ? [50, 100, 200, 400, 800, 1500]
      : stroke === "Medley"
        ? course === 50
          ? [200, 400]
          : [100, 200, 400]
        : [50, 100, 200];
  const prev = +$("distance").value || +query.get("distance");
  $("distance").replaceChildren(
    ...distances.map((d) => new Option(d + " m", d)),
  );
  const distance = distances.includes(prev)
    ? prev
    : distances.includes(100)
      ? 100
      : 200;
  $("distance").value = distance;
  const secs = $("seconds");
  secs.min = distance / 3;
  secs.max = distance * 2;
  if (reset || !config || distance !== config.distance)
    secs.value = +(
      distance * (stroke === "Breaststroke" ? 0.76 : 0.62)
    ).toFixed(2);
  if (
    !config &&
    +query.get("goal") >= distance / 3 &&
    +query.get("goal") <= distance * 2
  ) {
    secs.value = query.get("goal");
    if (["even", "fast", "build"].includes(query.get("pattern")))
      $("pacePlan").value = query.get("pattern");
  }
  secs.value = Math.max(
    +secs.min,
    Math.min(+secs.max, +secs.value || distance),
  );
  if (config?.course !== course) makePool(course);
  const seconds = +secs.value;
  const ratio = config ? time / config.seconds : stroke === "Breaststroke" ? .15 : .24;
  config = {
    stroke,
    course,
    distance,
    seconds,
    breakout: +$("breakout").value,
    tempo: +$("tempo").value / 100,
    ...Object.fromEntries(parameters.map(k=>[k,+$(k).value])),
  };
  config.plan = $("pacePlan").value;
  config.walls = planWalls(config).map((t, i) =>
    i === distance / course ? seconds : Math.round(t * 100) / 100,
  );
  $("pacePlan").disabled = course === distance;
  $("time").max = seconds;
  $("tempoOut").textContent = $("tempo").value + "%";
  $("breakOut").textContent = config.breakout + " m";
  $("eventTitle").textContent = distance + " m " + stroke;
  $("laps").replaceChildren();
  $("splits").replaceChildren();
  const n = distance / course;
  for (let i = 0; i < n; i++) {
    const b = document.createElement("button");
    b.textContent = (i + 1) * course + " m";
    b.title = "Start length " + (i + 1) + " · " + discipline(stroke, i, n);
    const split = config.walls[i + 1] - config.walls[i];
    const value = document.createElement("b");
    value.textContent = split.toFixed(2) + " s";
    b.append(" ", value);
    if (i) {
      const marker = document.createElement("span");
      marker.style.left = (100 * config.walls[i] / seconds) + "%";
      $("splits").append(marker);
    }
    b.title += " · Wall at " + config.walls[i + 1].toFixed(2) + " s";
    b.onclick = () => seek(config.walls[i]);
    $("laps").append(b);
  }
  seek(ratio * seconds);
  view();
}
function animate(now) {
  if (playing) {
    time = Math.min(
      config.seconds,
      time +
        Math.max(0, Math.min(0.15, (now - last) / 1000)) * +$("rate").value,
    );
    if (time >= config.seconds) run(false);
    draw();
  }
  last = now;
  requestAnimationFrame(animate);
}
$("save").onclick = async () => {
  run(false);
  const input = { ...config },
    button = $("save");
  button.disabled = true;
  $("message").textContent = "Building the full simulated motion track…";
  try {
    await new Promise((resolve) => setTimeout(resolve, 30));
    const n = Math.min(12000, Math.ceil(input.seconds * 25));
    const frames = [];
    for (let i = 0; i <= n; i++) {
      const f = raceAt(input, (input.seconds * i) / n);
      frames.push({
        t: f.t,
        headAxis: f.headAxis,
        limbAxes: f.limbAxes,
        joints: f.joints.map(([x, y, z]) => [x + f.x, y + f.depth, z, 1]),
      });
    }
    const result = await glb(frames, true);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([result], { type: "model/gltf-binary" }),
    );
    a.download =
      "Simulated-" +
      input.distance +
      "m-" +
      input.stroke +
      "-" +
      input.course +
      "m-pool.glb";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    $("message").textContent =
      "Exported " +
      (n + 1) +
      " simulated samples. No athlete measurements included.";
  } catch (e) {
    $("message").textContent = "Export failed. " + e.message;
  } finally {
    button.disabled = false;
  }
};
$("play").onclick = () => {
  if (time === config.seconds) time = 0;
  run(!playing);
};
$("homeView").onclick = () => { view(); draw(); };
canvas.addEventListener('keydown', event => {
  if (event.altKey || event.ctrlKey || event.metaKey) return
  const zoom = ['+', '=', '-', '_'].includes(event.key)
  const direction = ({ArrowLeft:-1,ArrowRight:1,ArrowUp:-1,ArrowDown:1})[event.key]
  if (!zoom && !direction) return
  event.preventDefault()
  const sphere = new T.Spherical().setFromVector3(vec.subVectors(camera.position,controls.target))
  if (zoom) sphere.radius *= ['+', '='].includes(event.key) ? .90 : 1/.90
  else if (['ArrowLeft','ArrowRight'].includes(event.key)) sphere.theta += direction*.12
  else sphere.phi = T.MathUtils.clamp(sphere.phi + direction*.12,.01,Math.PI-.01)
  camera.position.setFromSpherical(sphere).add(controls.target)
  draw()
})
function expand(on) {
  $("player").classList.toggle("expanded", on);
  $("expand").setAttribute("aria-pressed", String(on));
  $("expand").title = on ? "Exit expanded player" : "Expand player";
  $("expand").setAttribute("aria-label", $("expand").title);
}
$("expand").onclick = () => expand(!$("player").classList.contains("expanded"));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") expand(false);
  if (e.defaultPrevented || e.target.closest?.("input,select,textarea,summary,button,a,[contenteditable]") || e.ctrlKey || e.altKey || e.metaKey) return;
  if (e.code === "Space") {
    if (!e.repeat) $("play").click();
  } else if (e.key === "ArrowRight") $("step").click();
  else if (e.key === "ArrowLeft") $("retreat").click();
  else return;
  e.preventDefault();
});
$("retreat").onclick = () => seek(time - 1 / 30);
$("step").onclick = () => seek(time + 1 / 30);
$("time").oninput = () => seek(+$("time").value);
$("wall").onclick = () => seek(config.walls[frame.lap]);
$("approach").onclick = () => seek(Math.max(0,config.walls[frame.lap]-1.6));
$("surface").onclick = () => {
  seek(frame.surfaceStart + .12);
};
$("camera").onchange = () => {
  view();
  draw();
};
$("bones").onchange = draw;
for (const id of ["course", "distance", "seconds", "stroke", "pacePlan"])
  $(id).onchange = () => init(id === "stroke");
for (const id of ["tempo", "breakout"]) $(id).oninput = () => init();
const match = [...$("stroke").options].find(
  (o) => o.value.toUpperCase() === query.get("stroke"),
);
if (match) $("stroke").value = match.value;
if (query.get("course") === "SCM") $("course").value = "25";
function resize() {
  const w = canvas.clientWidth,
    h = canvas.clientHeight;
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  renderer.setSize(w, h, false);
  if (frame) {
    view();
    draw();
  }
}
scene.onBeforeRender = () => {
  for (const {sign, meshes} of ends) {
    const visible = camera.position.x * sign < config.course / 2 - .1;
    for (const mesh of meshes) mesh.visible = visible;
  }
  cameraRange.value = camera.position.distanceTo(controls.target);
};
controls.addEventListener("change", () => { if (config && !playing) renderer.render(scene, camera); });
new ResizeObserver(resize).observe(canvas);
resize();
init();
requestAnimationFrame(animate);
