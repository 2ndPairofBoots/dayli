"""One-reviewer 2D spot check. Only read the verified local race and existing model."""
import json
import subprocess
import sys
from pathlib import Path
from statistics import median

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server

# Prone heading right, anatomical left at top. Coordinates were hand-read on
# undecorated 4x enlargements of [565:765,430:580] before collecting pixels.
# Include a rejected pose (2493) for diagnostics. No predicted input to labels.
overhead = {
    2493: [(344,274),(344,316),(424,287),(424,311),(224,276),(224,319)],
    2496: [(363,276),(365,316),(437,284),(439,312),(245,278),(245,315)],
    2497: [(368,276),(369,316),(444,284),(445,312),(250,280),(250,313)],
    2500: [(390,274),(390,316),(470,276),(472,318),(270,281),(270,312)],
    2501: [(396,274),(396,316),(475,274),(475,318),(277,281),(277,311)]
}
ids = (11,12,15,16,25,26)
names = dict(zip(ids, ('L shoulder','R shoulder','L wrist','R wrist','L knee','R knee')))
labels = {f: {k:np.array([565,430])+(np.asarray(pt)+.5)/4-.5
              for k,pt in zip(ids,points)} for f,points in overhead.items()}
# Source resolution, camera-facing shoulder only. No submerged joints scored.
labels.update({4044:{11:np.array([597,320])},4620:{11:np.array([408,363])}})


class RecordImagePoints:
    def __init__(self, model):
        self.model = model

    def detect(self, image):
        self.width = image.width
        self.output = self.model.detect(image)
        return self.output


def multi_crop(probe, image, head, radius, direction):
    """Overhead review only. Fuse image positions, never hip-relative depth.

    Mirror across the direction of travel and swap anatomical sides back.
    The estimator receives the cap only, not a reviewer position or frame ID.
    """
    estimates = {joint: [] for joint in ids}
    for reflected, view in enumerate((image, server.cv.flip(image, 0))):
        seed = head.copy()
        if reflected:
            seed[1] = image.shape[0] - 1 - seed[1]
        for scale in (.82, .90, 1., 1.10, 1.20):
            r = radius * scale
            pose = server.infer(probe, view, seed, r, direction)
            if not pose:
                continue
            center = seed.copy()
            center[0] -= direction * max(160, round(r*18)) * .215
            # In a prone overhead view the anatomical left side is above
            # the right side when swimming right. Detect whole-body label flips
            # from both torso pairs, not hand ordering (wrists can cross).
            landmarks = probe.output.pose_landmarks[0]
            shoulder = landmarks[12].x - landmarks[11].x
            hips = landmarks[24].x - landmarks[23].x
            if shoulder * hips <= 0:
                continue
            swap = (shoulder < 0) != bool(reflected)
            for joint in ids:
                k = joint if not swap else joint + (1 if joint % 2 else -1)
                score = pose[[0,11,12,13,14,15,16,23,24,25,26].index(k)][3]
                if score < .8:
                    continue
                p = probe.output.pose_landmarks[0][k]
                pixel = center + direction*probe.width*np.array([.5-p.y,p.x-.5])
                if reflected:
                    pixel[1] = image.shape[0] - 1 - pixel[1]
                estimates[joint].append(pixel)
    result = {}
    for joint, samples in estimates.items():
        if len(samples) < 2:
            continue
        point = np.median(samples, axis=0)
        spread = np.median(np.linalg.norm(samples - point, axis=1))
        if spread <= radius * .5:
            result[joint] = dict(point=point.round(3).tolist(), votes=len(samples))
    return result


def temporal_check(samples, f):
    """Stabilize still-image measurements with nearby views of the same point.

    Require a direct prediction, a consistent cap track, and reciprocal optical
    flow. Never create a joint from a neighbour alone or cross a missing frame.
    """
    cv = server.cv
    gray, head, radius, direct = samples[f]
    positions = {k: [r['point']] for k, r in direct.items()}
    for step in (-1, 1):
        for n in (1, 2):
            other = samples.get(f + step * n)
            if not other:
                break
            source, seed, _, candidates = other
            if np.linalg.norm(head-seed) > n * radius:
                break
            keys = [k for k in direct if k in candidates]
            if not keys:
                continue
            start = np.float32([candidates[k]['point'] for k in keys])
            window = dict(winSize=(15,15), maxLevel=1)
            moved, ok, _ = cv.calcOpticalFlowPyrLK(source, gray, start, None, **window)
            back, valid, _ = cv.calcOpticalFlowPyrLK(gray, source, moved, None, **window)
            for i, k in enumerate(keys):
                if (ok[i,0] and valid[i,0] and np.linalg.norm(back[i]-start[i]) <= 1
                        and np.linalg.norm(moved[i]-direct[k]['point']) <= radius):
                    positions[k].append(moved[i])
    result = {}
    for k, points in positions.items():
        point = np.median(points,axis=0) if len(points) >= 3 else points[0]
        result[k] = {**direct[k], 'point': np.round(point,3).tolist(), 'frames':len(points)}
    return result


def main():
    if 'nationals' not in server.recordings:
        raise ValueError('The verified local race is required.')
    js = """import {nationals} from './nationals.js';
    const frames=nationals().frames;
    console.log(JSON.stringify(JSON.parse(process.argv[1]).map(i=>frames[i])))"""
    context = {i for k in overhead for i in range(k-2,k+3)} if '--export-points' in sys.argv else set()
    indices = sorted(set(labels) | context)
    seeds = json.loads(subprocess.check_output(
        ['node','--input-type=module','-e',js,json.dumps(indices)], cwd=server.ROOT))
    passed = {k for shot in json.loads((server.ROOT/'pose-audit.json').read_text()) for k in shot['passed']}
    cap = server.cv.VideoCapture(str(server.meet_path))
    output = []
    diagnostics = {}
    samples = {}
    try:
        with server.model() as model:
            probe = RecordImagePoints(model)
            for f, seed in zip(indices, seeds):
                if not seed.get('head') and f not in labels:
                    continue
                cap.set(1,f)
                ok, img = cap.read()
                assert ok and img.shape[:2] == (720,1280)
                direction = 1 if f in overhead or f in context else -1
                head = np.array(seed['head'])*[1280,720]
                radius = seed['radius']*720
                if f in context and (f not in labels or f in passed):
                    fused = multi_crop(probe, img, head, radius, direction)
                    samples[f] = (server.cv.cvtColor(img, server.cv.COLOR_BGR2GRAY), head, radius, fused)
                if f not in labels:
                    continue
                points = labels[f]
                center = head.copy()
                center[0] -= direction * max(160, round(radius*18)) * .215
                pose = server.infer(probe,img,head,radius,direction)
                readings = []
                for k, target in points.items():
                    error = score = None
                    pixel = None
                    if pose:
                        p = probe.output.pose_landmarks[0][k]
                        pixel = center + direction*probe.width*np.array([.5-p.y,p.x-.5])
                        error = float(np.linalg.norm(pixel-target))
                        score = pose[[0,11,12,13,14,15,16,23,24,25,26].index(k)][3]
                    output.append((f,k,error,score))
                    readings.append(dict(joint=names[k], target=target.tolist(),
                                         prediction=None if pixel is None else pixel.round(3).tolist(),
                                         score=score))
                diagnostics[f] = dict(passed=f in passed, readings=readings)
    finally:
        cap.release()
    if '--export-points' in sys.argv:
        for f in overhead.keys() & samples.keys():
            temporal = temporal_check(samples, f)
            for k, reading in zip(ids, diagnostics[f]['readings']):
                reading['consensus'] = temporal.get(k)
        (server.ROOT/'joint-checks.json').write_text(
            json.dumps(diagnostics, indent=2, allow_nan=False)+'\n', encoding='utf-8')
        return
    lines = ['# Image-point disagreement · one breaststroke race', '',
      'This diagnostic uses one reviewer’s approximate readings from undecorated video before retrieving predicted image points. It uses the stored cap seeds, local detector and crop convention in `inspect_poses.py`. The readings were independent of the predicted points. The frames were chosen from the existing audit and include adjacent frames from one movement. They cannot estimate general accuracy.', '',
      'Units are source pixels at 1280 × 720. The overhead arms and legs are small and blurred. Wrist locations are especially approximate. Side views show only the near shoulder. No submerged landmark was rated in the side views. Frames 2298, 2527 and 2531 lacked a clear enough limb outline for this check. The rejected frame 2493 is retained for diagnosis only.', '',
      'The comparison measures Euclidean disagreement with image landmarks after undoing crop rotation. The Stroke Lab export uses a different coordinate system, hip-relative model coordinates. No 3D error, physical distance, angle, speed or independent athlete identity follows from this check.', '']
    for label, keep in [('Overhead',lambda f:f in overhead and f in passed),
                        ('Side and finish',lambda f:f not in overhead and f in passed),
                        ('Rejected example',lambda f:f not in passed)]:
        rows = [(e,q) for f,k,e,q in output if keep(f)]
        good = [e for e,q in rows if e is not None and q >= .8]
        stats = f', median {median(good):.1f} px, maximum {max(good):.1f} px' if good else ''
        lines.append(f'- {label} · {len(good)} of {len(rows)} annotated points with model score ≥ 0.80{stats}.')
    lines += ['', 'The score threshold screens points only. A high score can coincide with a misplaced joint. Missing predictions stay blank. The table includes lower-scoring estimates so their failures remain visible.', '',
        '| Frame | Point | Score | Error (px) |','| ---: | --- | ---: | ---: |']
    for f,k,error,q in output:
        vals = f'{q:.2f} | {error:.1f}' if q is not None else '— | —'
        lines.append(f'| {f} | {names[k]} | {vals} |')
    lines += ['', 'Run `.venv/Scripts/python.exe -B tests/coach_joints.py` from the application folder with the existing local model and verified recording.', '']
    (server.ROOT/'JOINT-EVALUATION.md').write_text('\n'.join(lines), encoding='utf-8')
    for line in lines:
        if line.startswith('- '):
            print(line.replace('≥', '>=').replace('·', '-'))


if __name__ == '__main__':
    main()
