"""Local-only video indexing, sparse tracking and optional single-view pose inference."""

from pathlib import Path
import os, subprocess, tempfile, json, uuid, math, shutil, re
import cv2 as cv
import hashlib
from prepare_nationals import CASES, MEDIA as TEST_MEDIA, digest
from shots import forward_frames, reverse_frames, suggestions
from pool_vision import LaneRegistration, register, swimmer_lane, wall_view, sized
import numpy as np
from flask import Flask, request, send_from_directory, abort, jsonify

ROOT = Path(__file__).resolve().parent
cache = tempfile.TemporaryDirectory(prefix="swimmervision-")
MEDIA = Path(cache.name)
app = Flask(__name__, static_folder=str(ROOT / "dist"), static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024**3
clips = {}
recordings = {}
meet_path = ROOT / ".analysis" / "race.mp4"
if meet_path.is_file():
    with meet_path.open("rb") as stream:
        if (
            hashlib.file_digest(stream, "sha256").hexdigest()
            == "5989c103693595f9510a75f0e36cbf1d169d7ee6196a1d9e0130f8647b09f80a"
        ):
            recordings["nationals"] = meet_path
            clips["nationals"] = 4800
cv.setNumThreads(2)


@app.before_request
def local():
    if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
        abort(403)
    if request.method == "POST" and request.headers.get("X-SwimmerVision") != "local":
        abort(403)


@app.errorhandler(Exception)
def error(e):
    return jsonify(error=str(e)[:360]), getattr(e, "code", 400)


@app.get("/")
def index():
    return app.send_static_file("index.html")


# Only reviewed local fixtures are eligible. Do not expose a directory listing
# or serve unverified edits with the same filename and different timestamps.
test_clips = {}


@app.get("/api/nationals-tests")
def nationals_tests():
    available = []
    for case in CASES:
        stem = case["id"]
        key = "test-" + stem
        path = TEST_MEDIA / (stem + "-race.mp4")
        sidecar = path.with_suffix(".sha256")
        if not path.is_file() or not sidecar.is_file():
            continue
        stamp = (path.stat().st_mtime_ns, sidecar.stat().st_mtime_ns)
        if test_clips.get(key) != (path, stamp):
            if digest(path) != sidecar.read_text().strip():
                test_clips.pop(key, None)
                clips.pop(key, None)
                continue
            test_clips[key] = (path, stamp)
            clips[key] = case["span"][1] - case["span"][0]
        available.append(stem)
    return jsonify(available)


@app.get("/media/<key>")
def media(key):
    if key not in clips:
        abort(404)
    if key == "nationals":
        return send_from_directory(meet_path.parent, meet_path.name, conditional=True)
    if key in test_clips:
        path = test_clips[key][0]
        return send_from_directory(path.parent, path.name, conditional=True)
    return send_from_directory(MEDIA, key + ".mp4", conditional=True)


def timestamps(path):
    data = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-select_streams",
            "v:0",
            "-show_entries",
            "frame=best_effort_timestamp_time",
            "-of",
            "json",
            str(path),
        ]
    )
    times = [float(f["best_effort_timestamp_time"]) for f in json.loads(data)["frames"]]
    if len(times) < 2 or any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError(
            "Need at least two frames with increasing presentation timestamps."
        )
    return times


@app.post("/api/import")
def ingest():
    key = uuid.uuid4().hex
    src = MEDIA / (key + ".input")
    try:
        request.files["file"].save(src)
        pts = timestamps(src)
        return make_proxy(src, key, pts)
    finally:
        src.unlink(missing_ok=True)


@app.post("/api/youtube")
def youtube():
    from youtube_import import import_youtube

    request.max_content_length = 1024
    return import_youtube(request.get_json(), MEDIA, make_proxy)


@app.post("/api/recording")
def recording():
    """Spool a long recording to disk once. Decode only requested races."""
    request.max_content_length = 32 * 1024**3
    if (
        not request.content_length
        or request.content_length > shutil.disk_usage(MEDIA).free - 1024**3
    ):
        raise ValueError("Insufficient space for a temporary copy of the meet.")
    key = uuid.uuid4().hex
    src = MEDIA / (key + ".meet")
    try:
        with src.open("wb") as stream:
            shutil.copyfileobj(request.stream, stream, length=1024**2)
        if src.stat().st_size != request.content_length:
            raise ValueError("Recording transfer was interrupted.")
    except Exception:
        src.unlink(missing_ok=True)
        raise
    recordings[key] = src
    return dict(key=key)


@app.post("/api/excerpt")
def excerpt():
    q = request.json
    src = recordings.get(q["key"])
    if not src:
        abort(404)
    start, end = float(q["start"]), float(q["end"])
    if not (0 <= start < end and end - start <= 3600):
        raise ValueError("Select an interval up to one hour.")
    return make_proxy(src, uuid.uuid4().hex, None, start, end)


def make_proxy(src, key, pts, start=0, end=None):
    path = MEDIA / (key + ".mp4")
    if path.exists():
        raise FileExistsError("Clip already exists.")
    try:
        return _build_proxy(src, key, path, pts, start, end)
    except Exception:
        clips.pop(key, None)
        path.unlink(missing_ok=True)
        raise


def _build_proxy(src, key, path, pts, start, end):
    seek = ["-ss", str(start), "-t", str(end - start)] if end is not None else []
    # showinfo runs before rebasing so non-keyframe seeks retain the true
    # first frame offset. Read only this interval, never probe the entire meet.
    log = subprocess.run(
        [
            "ffmpeg",
            "-nostats",
            "-loglevel",
            "info" if seek else "error",
            "-protocol_whitelist",
            "file,pipe",
            *seek,
            "-i",
            str(src),
            "-map",
            "0:v:0",
            "-an",
            "-vf",
            ("showinfo=checksum=0," if seek else "")
            + "setpts=PTS-STARTPTS,scale='min(iw,1280)':'min(ih,960)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "17",
            "-g",
            "20",
            "-enc_time_base",
            "1:90000",
            "-fps_mode",
            "passthrough",
            "-movflags",
            "+faststart",
            str(path),
        ],
        stderr=subprocess.PIPE,
    )
    if log.returncode:
        raise ValueError("Cannot decode recording. Check video format and clip times.")
    if seek:
        pts = [
            start + float(v)
            for v in re.findall(
                rb"showinfo[^\n]+?\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:([0-9.e+-]+)",
                log.stderr,
            )
        ]
        if len(pts) < 2:
            raise ValueError("No frames at this time. Check the offset and clip times.")
    proxy = timestamps(path)
    if (
        len(proxy) != len(pts)
        or max(abs(a - b + pts[0]) for a, b in zip(proxy, pts)) > 0.002
    ):
        raise ValueError(
            "Proxy frame mismatch. Convert the clip to a standard MP4 and retry."
        )
    cuts = []
    pool_views = []
    cap = cv.VideoCapture(str(path))
    try:
        prev = None
        while True:
            ok, img = cap.read()
            if not ok:
                break
            index = int(cap.get(cv.CAP_PROP_POS_FRAMES)) - 1
            if index % 5 == 0:
                candidate = wall_view(sized(img))
                if candidate:
                    pool_views.append(dict(f=index, **candidate))
            small = cv.resize(img, (80, 48), interpolation=cv.INTER_AREA)
            if prev is not None and cv.absdiff(prev, small).mean() > 43:
                cuts.append(index)
            prev = small
        total = int(cap.get(cv.CAP_PROP_POS_FRAMES))
    finally:
        cap.release()
    if total != len(pts):
        raise ValueError("Decoder could not read all frames.")
    clips[key] = total
    return dict(
        key=key,
        url="/media/" + key,
        frames=[dict(t=t, pts=p) for t, p in zip(proxy, pts)],
        cuts=cuts,
        poolViews=pool_views,
    )


def stabilize(prev, gray, head):
    mask = np.full_like(prev, 255)
    if head is not None:
        cv.circle(mask, tuple(np.int32(head)), max(20, prev.shape[1] // 9), 0, -1)
    pts = cv.goodFeaturesToTrack(prev, 220, 0.015, 10, mask=mask)
    if pts is None:
        return
    flow, ok, err = cv.calcOpticalFlowPyrLK(
        prev, gray, pts, None, winSize=(21, 21), maxLevel=3
    )
    valid = (ok.ravel() > 0) & (err.ravel() < 18)
    if valid.sum() < 9:
        return
    mat, inlier = cv.estimateAffinePartial2D(
        pts[valid], flow[valid], ransacReprojThreshold=2.2
    )
    if mat is None or inlier.sum() < max(8, valid.sum() * 0.53):
        return
    if not 0.9 < np.linalg.norm(mat[0, :2]) < 1.1:
        return
    return mat


def patch(img, p, r):
    return cv.getRectSubPix(img, (2 * r + 1, 2 * r + 1), tuple(map(float, p)))


def _cap_step(img, head, template, velocity):
    """One step from a manual seed. A plausible cap alone does not confirm identity."""
    if np.std(template.astype("f"), axis=(0, 1)).max() < 4:
        return None, 0, "appearance"
    r = len(template) // 2
    s = max(18, r * 3)
    center = head + velocity
    roi = patch(img, center, r + s)
    matches = cv.matchTemplate(roi, template, cv.TM_CCOEFF_NORMED)
    # The old search used the global maximum over three radii. An adjacent
    # identical swimmer could win even when our cap was in the expected place.
    # Gate the innovation, not the speed, in either tracking direction.
    allowed = np.zeros(matches.shape, dtype=np.uint8)
    cv.circle(allowed, (s, s), max(9, round(1.4 * r)), 255, -1)
    _, score, _, loc = cv.minMaxLoc(matches, mask=allowed)
    if score < 0.60:
        reason = "jump" if cv.minMaxLoc(matches)[1] >= 0.60 else "occluded"
        return None, 0, reason
    new = center + np.array(loc) - s
    # getRectSubPix replicates border pixels. Do not certify a clipped cap.
    if (new < r).any() or (new + r >= img.shape[1::-1]).any():
        return None, 0, "edge"
    # Compare spatially distinct peaks only. A tied maximum cannot be
    # resolved by scan order, even if both patches have excellent scores.
    cv.circle(allowed, loc, max(3, round(0.85 * r)), 0, -1)
    runner_up = cv.minMaxLoc(matches, mask=allowed)[1]
    if runner_up >= max(0.55, score - 0.065):
        return None, 0, "ambiguous"
    # Normalized correlation ignores additive channel shifts. Check the
    # centre against the original seed independently, without updating it
    # through spray, a neighbouring cap or a gradual change in appearance.
    x, y = loc
    trim = r // 3
    end = len(template) - trim
    ref = cv.mean(template[trim:end, trim:end])[:3]
    found = cv.mean(roi[y + trim:y + end, x + trim:x + end])[:3]
    if max(abs(a - b) for a, b in zip(ref, found)) > 58:
        return None, 0, "appearance"
    # A stationary rope or deck can dominate the outer patch after the
    # cap disappears. Check the central half separately when textured.
    trim = r // 2
    end = len(template) - trim
    core = template[trim:end, trim:end]
    if cv.meanStdDev(core)[1].max() >= 12:
        current = roi[y + trim:y + end, x + trim:x + end]
        if cv.matchTemplate(current, core, cv.TM_CCOEFF_NORMED)[0, 0] < 0.30:
            return None, 0, "occluded"
    return new, score, None


def follow(img, head, template, velocity):
    return _cap_step(img, head, template, velocity)[:2]


def _local_recover(previous, current, head, seed, velocity):
    """Continue after a jump or occlusion only while identity remains unique.

    The last accepted patch can follow a gradual appearance change that the
    original click no longer scores. Require a distinct local peak, a reverse
    match to the last supported centre, and agreement with the original seed.
    An ambiguous seed match still needs a new coach selection.
    """
    radius = len(seed) // 2
    recent = patch(previous, head, radius)
    pos, score, _ = _cap_step(current, head, recent, velocity)
    if pos is None or score < 0.72:
        return
    if np.linalg.norm(pos - head - velocity) > max(3, 0.55 * radius):
        return
    now = patch(current, pos, radius)
    back, back_score, _ = _cap_step(previous, pos, now, -velocity)
    if back is None or back_score < 0.72 or np.linalg.norm(back - head) > max(1.5, 0.20 * radius):
        return
    margin = radius // 2
    center = seed[margin:-margin, margin:-margin]
    target = now[margin:-margin, margin:-margin]
    if max(abs(a - b) for a, b in zip(cv.mean(seed)[:3], cv.mean(now)[:3])) > 58:
        return
    if max(abs(a - b) for a, b in zip(cv.mean(center), cv.mean(target))) > 45:
        return
    if cv.meanStdDev(center)[1].max() >= 12:
        if cv.matchTemplate(target, center, cv.TM_CCOEFF_NORMED)[0, 0] < 0.30:
            return
    original = float(cv.matchTemplate(now, seed, cv.TM_CCOEFF_NORMED)[0, 0])
    if original < 0.50:
        return
    seed_pos, _, seed_reason = _cap_step(current, head, seed, velocity)
    if seed_reason == "ambiguous":
        return
    if seed_pos is not None and np.linalg.norm(seed_pos - pos) > max(2.0, 0.35 * radius):
        return
    return pos, original


def _check_motion(previous, current, head, seed, velocity):
    """Use independent, reciprocal local correlation to check a weak seed match.

    Require a distinct, near-prediction peak in both frames, a round trip to
    the same cap and agreement with the centre of the original selection.
    These positions are provisional and cannot supply measurements.
    """
    radius = len(seed)//2
    recent = patch(previous,head,radius)
    pos, score, _ = _cap_step(current,head,recent,velocity)
    if pos is None or score < .8 or np.linalg.norm(pos-head-velocity) > max(3, .55*radius):
        return
    now = patch(current,pos,radius)
    back, score, _ = _cap_step(previous,pos,now,-velocity)
    if back is None or score < .8 or np.linalg.norm(back-head) > max(1.5,.15*radius):
        return
    margin = radius // 2
    center = seed[margin:-margin,margin:-margin]
    target = now[margin:-margin,margin:-margin]
    if cv.meanStdDev(center)[1].max() < 12:
        return
    if max(abs(x-y) for x,y in zip(cv.mean(center),cv.mean(target))) > 45:
        return
    core = cv.matchTemplate(target,center,cv.TM_CCOEFF_NORMED)[0,0]
    original = cv.matchTemplate(now,seed,cv.TM_CCOEFF_NORMED)[0,0]
    if core >= .50 and original >= .50 and max(core,original) >= .65:
        return pos,float(original)


def model():
    import mediapipe as mp

    vision = mp.tasks.vision
    return vision.PoseLandmarker.create_from_options(
        vision.PoseLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(
                model_asset_path=str(ROOT / "models/pose.task")
            ),
            min_pose_detection_confidence=0.42,
            min_pose_presence_confidence=0.45,
        )
    )


def infer(det, img, head, radius, direction, preview=None):
    import mediapipe as mp

    side = min(max(img.shape[:2]), max(160, round(radius * 18)))
    center = head.copy()
    center[0] -= direction * side * 0.215
    crop = patch(img, center, side // 2)
    rot = np.rot90(crop, direction) if direction else crop
    image = mp.Image(
        image_format=mp.ImageFormat.SRGB, data=cv.cvtColor(rot, cv.COLOR_BGR2RGB)
    )
    pred = det.detect(image)
    if not pred.pose_landmarks:
        return
    face = pred.pose_landmarks[0][0]
    X, Y = (head - center) / side
    if direction:
        X, Y = direction * Y, -direction * X
    if math.hypot(face.x - 0.5 - X, face.y - 0.5 - Y) > 0.14:
        return
    js = []
    pixels = []
    for k in [0, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28, 19, 20, 31, 32]:
        l = pred.pose_world_landmarks[0][k]
        image_point = pred.pose_landmarks[0][k]
        conf = min(l.visibility, l.presence, image_point.visibility, image_point.presence)
        # Invert the rotation and crop in image space. World landmarks have a
        # different origin and cannot be used to place a box in source pixels.
        dx, dy = image_point.x - .5, image_point.y - .5
        if direction:
            dx, dy = -direction * dy, direction * dx
        p = (center + np.array([dx, dy]) * crop.shape[0]) / [img.shape[1], img.shape[0]]
        if max(abs(dx), abs(dy)) > .5 or not np.all((p >= 0) & (p <= 1)):
            conf = 0.
        pixels.append(p)
        x, y = (-direction * l.y, -direction * l.x) if direction else (l.x, -l.y)
        js.append([x, y, -l.z, conf])
    if min(js[k][3] for k in [1, 2, 7, 8]) >= 0.5:
        if preview is not None and min(j[3] for j in js) >= .55:
            preview["bodyBox"] = np.concatenate(
                (np.min(pixels, axis=0), np.max(pixels, axis=0))
            ).round(6).tolist()
        return js


@app.get("/api/nationals")
def nationals():
    return dict(available="nationals" in recordings)


def video_path(key):
    if key in test_clips:
        return test_clips[key][0]
    return meet_path if key == "nationals" else MEDIA / (key + ".mp4")


@app.get("/api/pool-views/<key>")
def pool_views(key):
    if key != "nationals" and key not in test_clips:
        abort(404)
    if key not in clips:
        abort(404)
    name = key.removeprefix("test-")
    return send_from_directory(ROOT / ".analysis" / "vision", name + ".json")


@app.post("/api/pool-camera")
def pool_camera():
    data = request.json
    key = data["key"]
    if key not in clips:
        abort(404)
    i = int(data["f"])
    if not 0 <= i < clips[key]:
        abort(400)
    cap = cv.VideoCapture(str(video_path(key)))
    try:
        if "points" not in data:
            cap.set(cv.CAP_PROP_POS_FRAMES, i)
            ok, frame = cap.read()
            if not ok:
                raise ValueError("Video frame unavailable")
            if "head" in data:
                head = np.asarray(data["head"], dtype=float)
                if head.shape != (2,) or not np.isfinite(head).all() or np.any((head < 0) | (head > 1)):
                    abort(400)
                return jsonify(lane=swimmer_lane(sized(frame), head.tolist()))
            return jsonify(wall_view(sized(frame)))
        first, end = int(data["first"]), int(data["end"])
        points = np.asarray(data["points"], dtype=float)
        if not (0 <= first <= i < end <= clips[key] and end-first <= 361
                and points.shape == (4, 2) and np.isfinite(points).all()
                and points.min() >= 0 and points.max() <= 1):
            abort(400)
        return jsonify(register(cap, first, end, i, points))
    finally:
        cap.release()


@app.post("/api/suggest")
def suggest():
    data = request.json
    key = data["key"]
    if key not in clips:
        abort(404)
    anchor = data["anchor"]
    cap = cv.VideoCapture(str(video_path(key)))
    try:

        def frame(i):
            if not 0 <= i < clips[key]:
                abort(400)
            cap.set(cv.CAP_PROP_POS_FRAMES, i)
            ok, im = cap.read()
            if not ok:
                raise ValueError("Frame unavailable.")
            return im

        ref = frame(anchor["f"])
        h, w = ref.shape[:2]
        template = patch(
            ref,
            np.array(anchor["head"]) * [w, h],
            max(4, min(100, int(anchor["radius"] * w))),
        )
        return jsonify(suggestions(frame(data["f"]), template))
    finally:
        cap.release()


def _lane_allows(previous, current, point):
    """Ropes can veto a match, never supply a position or restore identity."""
    if previous is None:
        return True
    x, y = point

    def bounds(lane):
        a, b, c, d = lane["points"]
        return np.array([
            u[1] + (x - u[0]) * (v[1] - u[1]) / (v[0] - u[0])
            for u, v in ((a, b), (d, c))
        ])

    # Compare at the cap's column, not the ends of a diagonal or tapering lane.
    # A missing guide must not reset the lock or produce a new overlay.
    top, bottom = bounds(previous)
    if not top < y < bottom:
        return False
    if current is None:
        return True
    upper, lower = bounds(current)
    # Permit a pan but not a jump to the next pair or a doubled lane.
    tolerance = .45 * min(bottom - top, lower - upper)
    return max(abs(upper - top), abs(lower - bottom)) < tolerance


def pass_track(images, anchor, rows, det):
    registration = LaneRegistration()
    last_lane = None
    head = prev = lastpose = None
    velocity = np.zeros(2)
    prev_thumb = last_index = None
    prior_image = None
    steps = 0
    recovered = 0
    origin = "Manual"
    for i, img in images:
        if rows[i] and i != anchor["f"]:
            break
        h, w = img.shape[:2]
        gray = cv.cvtColor(img, cv.COLOR_BGR2GRAY)
        thumb = cv.resize(img, (80, 48), interpolation=cv.INTER_AREA)
        if head is None:
            head = np.array(anchor["head"]) * [w, h]
            r = max(4, min(100, int(anchor["radius"] * w)))
            template = patch(img, head, r)
            score = 1.0
            origin = "Manual"
            cal = (
                np.array(anchor["points"], float) * [w, h]
                if anchor.get("points")
                else None
            )
        else:
            # Check for a missed jump cut even when the same cap patch appears
            # on both sides. Use the same scene change guard as the importer.
            if cv.absdiff(thumb, prev_thumb).mean() > 43:
                rows[last_index].setdefault("identityStops", []).append(
                    dict(frame=i, reason="cut")
                )
                break
            if cal is not None and not anchor["fixed"]:
                mat = stabilize(prev, gray, head)
                cal = cal @ mat[:, :2].T + mat[:, 2] if mat is not None else None
            old = head
            head, score, reason = _cap_step(img, old, template, velocity)
            origin = "Template match"
            if head is None:
                recovered_pos = None
                # Ambiguous, appearance, edge and cut stops stay with the coach.
                if reason in {"jump", "occluded"} and recovered < 6:
                    recovered_pos = _local_recover(prior_image, img, old, template, velocity)
                if recovered_pos is None:
                    stop = dict(frame=i, reason=reason)
                    # A reciprocal match can still follow the pool instead of the
                    # cap. Offer it to a reviewer only, never propagate a new seed.
                    if steps >= 3 and reason in {"ambiguous", "occluded"}:
                        check = _check_motion(prior_image, img, old, template, velocity)
                        if check and _lane_allows(last_lane, None, check[0] / [w, h]):
                            point, similarity = check
                            stop["candidate"] = dict(head=(point/[w,h]).tolist(), radius=anchor["radius"],
                                                     score=round(similarity,3))
                    rows[last_index].setdefault("identityStops", []).append(stop)
                    break
                head, score = recovered_pos
                origin = "Local match"
                recovered += 1
            else:
                recovered = 0
            velocity = 0.55 * velocity + 0.45 * (head - old)
        row = dict(
            head=(head / [w, h]).tolist(),
            score=round(score, 3),
            seg=anchor["f"],
            radius=anchor["radius"],
            origin=origin,
            medium=anchor["medium"],
        )
        # Check both template and local matches before publishing any cap, pose
        # or scale. This identity check is independent of displaying a lane map.
        if anchor["medium"] == "Above water":
            preview = sized(img)
            lane = swimmer_lane(preview, row["head"])
            if not _lane_allows(last_lane, lane, row["head"]):
                rows[last_index].setdefault("identityStops", []).append(
                    dict(frame=i, reason="jump")
                )
                break
            if lane:
                last_lane = lane
        if anchor.get("autoLane") and anchor["medium"] == "Above water" and not anchor.get("points"):
            if lane:
                row["laneGuide"] = lane["points"]
            registered = registration.observe(preview, i, lane)
            if registered:
                row["laneWall"] = registered
        if cal is not None:
            line = cal[1] - cal[0]
            if line @ line > 100:
                ratio = (head - cal[0]) @ line / (line @ line)
                d = anchor["a"] + ratio * (anchor["b"] - anchor["a"])
                if 0 <= ratio <= 1 and row["score"] >= 0.7:
                    row["d"] = round(float(d), 5)
                row["points"] = (cal / [w, h]).tolist()
        if det:
            js = infer(det, img, head, r, anchor["direction"], row)
            if js and lastpose:
                for l, old_joint in zip(js, lastpose):
                    if min(old_joint[3], l[3]) > 0.55:
                        l[:3] = [0.74 * a + 0.26 * b for a, b in zip(l, old_joint)]
            if js:
                row["joints"] = js
            lastpose = js
        if rows[i].get("identityStops"):
            # The reverse pass starts from the same manual seed.
            row["identityStops"] = rows[i]["identityStops"]
        rows[i] = row
        prev = gray
        prev_thumb, last_index = thumb, i
        prior_image = img
        steps += 1


@app.post("/api/track")
def track():
    opts = request.json
    key = opts["key"]
    if key not in clips:
        abort(404)
    total = clips[key]
    anchors = {int(a["f"]): a for a in opts["anchors"]}
    if not anchors:
        raise ValueError("Select the cap in the source video first.")
    bounds = sorted({0, total, *anchors, *opts["cuts"]})
    if bounds[0] != 0 or bounds[-1] != total or total in anchors:
        abort(400)
    det = model() if opts.get("pose") else None
    cap = cv.VideoCapture(str(video_path(key)))
    rows = [{} for _ in range(total)]
    try:
        for k, f in enumerate(bounds[:-1]):
            if f not in anchors:
                continue
            anchor = anchors[f]
            pass_track(forward_frames(cap, f, bounds[k + 1]), anchor, rows, det)
            if anchor.get("both") and k and f not in opts["cuts"]:
                # Do not overwrite a confirmed track or copy calibration through a cut.
                first = bounds[k - 1] + int(bounds[k - 1] in anchors)
                if first < f:
                    pass_track(reverse_frames(cap, first, f + 1), anchor, rows, det)
    finally:
        cap.release()
        if det:
            det.close()
    # A stop belongs to the last supported observation. Leave every missing
    # row empty and clear stale stops resolved by another manual anchor.
    for cut in set(opts["cuts"]):
        if 0 < cut < total:
            for i, gap in ((cut - 1, cut), (cut, cut - 1)):
                if rows[i] and not rows[gap]:
                    rows[i].setdefault("identityStops", []).append(dict(frame=gap, reason="cut"))
    for row in rows:
        if "identityStops" in row:
            stops = [stop for stop in row.pop("identityStops") if not rows[stop["frame"]]]
            if stops:
                row["identityStops"] = stops
    return jsonify(rows)


if __name__ == "__main__":
    app.run("127.0.0.1", int(os.environ.get("PORT", 5178)), debug=False)
