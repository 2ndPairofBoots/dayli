"""Local lane-rope recognition and short-range pool registration."""
from itertools import combinations

import cv2 as cv
import numpy as np


def swimmer_lane(frame, head):
    """Find the visible rope pair around a cap, without inferring lane ID or distance."""
    h, w = frame.shape[:2]
    if min(h, w) < 64 or not isinstance(head, (list, tuple, np.ndarray)):
        return
    try:
        point = np.asarray(head)
    except ValueError:
        return
    if (point.shape != (2,) or point.dtype.kind not in 'iuf' or not np.isfinite(point).all()
            or not ((point > 0) & (point < 1)).all()):
        return
    x, y = point * [w, h]
    b, g, r = cv.split(frame.astype(np.int16))
    # Look for narrow red/yellow floats or saturated blue ropes. Reject dark
    # pool-floor stripes and require blue water on both sides of a rope.
    water = (b - r > 28) & (b > 80)
    warm = (r - b > 20) & (r > 65)
    blue = (b > 98) & (b - g > 55) & (2 * g < b + 16)
    # An overhead view can have blue water as saturated as the ropes.
    # Only bypass that ambiguity when a full wall fit is supported by both
    # ropes at the probe. A single red pixel at the click is not evidence.
    wall_rows = None
    if np.count_nonzero(warm) >= .001 * h * w:
        wall_rows = rope_segments(frame)
        pair = wall_view(frame, probe=(x, y), rows=wall_rows)
        if pair:
            return pair
    if np.count_nonzero(blue) > .25 * h * w:
        return
    dark = (b > 55) & (b - g > 22) & (r > g + 3) & (b > r)
    dy = max(5, round(.023 * h))
    surrounds = cv.blur(water.astype(np.float32), (9, 3))
    valid = (surrounds[:-2*dy] > .45) & (surrounds[2*dy:] > .45)
    floats = (warm | blue | dark).astype(np.uint8)
    floats[dy:-dy] &= valid & ((g[2*dy:] + g[:-2*dy] > 2*g[dy:-dy] + 28) | warm[dy:-dy])
    floats[:dy] = floats[-dy:] = 0

    # One rising edge per column avoids voting for the same rope repeatedly.
    edges = cv.subtract(floats, np.roll(floats, 1, axis=0))
    lines = cv.HoughLinesP(edges, 1, np.pi / 180, max(20, int(.075*w)),
                           minLineLength=.2*w, maxLineGap=.04*w)
    if lines is None:
        return
    # Refine to the centre of the floats and merge duplicate edge detections.
    # Keep only spans with actual support on both sides of the click.
    candidates = []
    for a, u, z, v in lines.reshape(-1, 4):
        if z-a < .2*w or abs(v-u) > .4*(z-a) or not a < x < z:
            continue
        xs = np.arange(a, z+1)
        yy = np.rint(u + (xs-a) * (v-u) / (z-a)).astype(int)
        offsets = np.arange(-4, 5)[:, None]
        votes = floats[yy + offsets, xs]
        good = votes.any(axis=0)
        if good.mean() < .58:
            continue
        hits = votes[:, good]
        centres = yy[good] + (hits * offsets).sum(axis=0) / hits.sum(axis=0)
        xpos = xs[good] - x
        offset = xpos.mean()
        dx = xpos - offset
        slope = (dx @ centres) / (dx @ dx)
        level = centres.mean() - slope * offset
        if np.median(abs(centres - level - slope * xpos)) > 2:
            continue
        candidates.append((good.sum(), level, slope, a, z))
    ropes = []
    for _, level, slope, a, z in sorted(candidates, reverse=True):
        if all(abs(level - line[0]) > max(6, .02*h) for line in ropes):
            ropes.append((level, slope, a, z))
    ropes.sort()
    k = sum(row[0] < y for row in ropes)
    if not 0 < k < len(ropes):
        return
    top, bottom = ropes[k-1:k+1]
    gap = bottom[0] - top[0]
    if not max(12, .038*h) <= gap <= .45*h or min(y-top[0], bottom[0]-y) < max(4, .15*gap):
        return
    # If another rope is visible, an oversized interval suggests a missing rope.
    nearby = np.diff([row[0] for row in ropes])
    for i in (k-2, k):
        if 0 <= i < len(nearby) and gap > 1.8 * nearby[i]:
            return
    left, right = max(top[2], bottom[2]), min(top[3], bottom[3])
    if right-left < .2*w or min(x-left, right-x) < .025*w:
        return
    # Hough voting may lose a partially obscured rope even when its red
    # section is still visible. A conflicting segment vetoes the wide lane.
    if wall_rows is not None:
        for a, u, b, v in wall_rows:
            if min(right, b) - max(left, a) < .06*w:
                continue
            middle = (max(left, a) + min(right, b)) / 2
            level = u + (middle-a)*(v-u)/(b-a)
            if (top[0]+top[1]*(middle-x)+.2*gap < level <
                    bottom[0]+bottom[1]*(middle-x)-.2*gap):
                return
    points = []
    for line, col in ((top, left), (top, right), (bottom, right), (bottom, left)):
        row = line[0] + line[1] * (col-x)
        points.append([col, row])
    for a, b in ((0, 3), (1, 2)):
        if not .55 * gap < points[b][1] - points[a][1] < 1.45 * gap:
            return
    return dict(points=(np.asarray(points) / [w, h]).round(6).tolist())


def rope_segments(frame):
    """Find long, thin red sections. Endpoints are in working image pixels."""
    b, g, r = cv.split(frame.astype(np.int16))
    mask = ((r > g + 19) & (r > b - 28) & (r > 38)).astype('uint8') * 255
    mask = cv.morphologyEx(mask, cv.MORPH_CLOSE, np.ones((1, 11), np.uint8))
    h, w = mask.shape
    rows = []
    for contour in cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_NONE)[0]:
        x, y, width, height = cv.boundingRect(contour)
        if (width < max(30, w * .074) or height > width * .4 or
                x <= 2 or x + width >= w - 1 or y <= 1 or y + height >= h - 1):
            continue
        dx, dy, u, v = cv.fitLine(contour, cv.DIST_L2, 0, .01, .01).ravel()
        if abs(dx) < .92:
            continue
        slope = float(dy / dx)
        a = v + (x-u)*slope
        z = v + (x+width-1-u)*slope
        pts = contour.reshape(-1,2)
        if np.percentile(np.abs(pts[:,1]-a-slope*(pts[:,0]-x)),90) > 5:
            continue
        rows.append([x, a, x+width-1, z])
    # Reflections and white water can split a red section. Merge only two
    # sufficiently long, mutually collinear fragments across a short gap.
    # The wall fit still requires at least four *different* ropes.
    if 1 < len(rows) <= 40:
        joined = []
        for x, a, z, b in sorted(rows):
            slope = (b-a)/(z-x)
            for prev in reversed(joined):
                gap = x-prev[2]
                if not 0 < gap <= min(.075*w, .55*min(z-x,prev[2]-prev[0])):
                    continue
                prev_slope = (prev[3]-prev[1])/(prev[2]-prev[0])
                if abs(slope-prev_slope) < .04 and max(
                        abs(prev[3]+slope*gap-a), abs(prev[3]+prev_slope*gap-a)) < 2.5:
                    prev[2:] = [z,b]
                    break
            else:
                joined.append([x,a,z,b])
        rows = joined
    return np.array(sorted(rows, key=lambda e:e[1]), dtype=float).reshape(-1,4)


def _visible_extension(frame, pair, x, wall):
    """Trace both rope ridges beyond the red tips, at most one red span."""
    h,w = frame.shape[:2]
    result = pair.copy()
    for row in result:
        a,u,b,v = row
        if a < x < b:
            continue
        sign = 1 if wall == 'left' else -1
        tip = b if sign == 1 else a
        if not 0 <= sign*(x-tip) <= b-a:
            return
        stop = round(x) + sign*max(8,round(.02*w))
        xs = np.arange(int(tip)+sign, stop+sign, sign)
        slope = (v-u)/(b-a)
        levels = u + slope*(xs-a)
        yy = np.rint(levels).astype(int)
        if xs.min() < 0 or xs.max() >= w or yy.min() < 6 or yy.max() >= h-6:
            return
        # Red tips may lead into dark blue OR reflective white floats.
        # Look for a narrow, consistent ridge of either polarity relative
        # to local water on both sides, including at the clicked column.
        stripe = frame[yy + np.arange(-6,7)[:,None],xs].astype(np.float32)
        colour = stripe[4:9].mean(axis=0)
        flanks = (stripe[:3].mean(axis=0)+stripe[-3:].mean(axis=0))/2
        delta = colour-flanks
        change = np.median(delta,axis=0)
        contrast = np.linalg.norm(change)
        if contrast < 23:
            return
        strong = delta @ (change/contrast) > 16
        if strong.mean() < .6 or strong[-20:].mean() < .55:
            return
        j = 2 if sign == 1 else 0
        row[j:j+2] = [stop, levels[-1]]
    return result


def _transition_support(frame, rows, wall):
    """Reject colour ramps where the red threshold drifts along each rope.

    The contour mask accepts faded floats for the visual lane guide. A
    distance scale additionally needs a clear colour step from water/blue
    floats to red at the proposed 5 m mark on several different ropes.
    """
    h,w = frame.shape[:2]
    into_red = -1 if wall == 'left' else 1
    tips = rows[:,2 if wall == 'left' else 0]
    taps = max(4, round(.012*w))
    xs = tips[:,None].astype(int) + into_red*np.arange(-taps,taps)
    slope = (rows[:,3]-rows[:,1])/(rows[:,2]-rows[:,0])
    ys = np.rint(rows[:,1,None] + slope[:,None]*(xs-rows[:,0,None])).astype(int)
    visible = ((xs >= 0) & (xs < w) & (ys >= 2) & (ys < h-2)).all(axis=1)
    if visible.sum() < 4:
        return False
    strip = frame[ys[visible,:,None]+np.arange(-2,3),xs[visible,:,None]].astype(np.int16)
    red = (strip[...,2]-strip[...,0]).max(axis=2)
    outer = np.median(red[:,:taps],axis=1)
    inner = np.median(red[:,taps:],axis=1)
    supported = (inner > 15) & (inner-outer > 48)
    return supported.sum() >= max(4, .6*len(rows))


def wall_view(frame, probe=None, rows=None):
    """Fit both ends of at least four ropes by consensus, without assuming lane IDs."""
    if rows is None:
        rows = rope_segments(frame)
    h,w = frame.shape[:2]
    if not 4 <= len(rows) <= 30:
        return
    best = None
    for first,last in combinations(rows,2):
        span = last-first
        if min(span[1],span[3]) < .21*h or max(abs(span[0]),abs(span[2])) > .95*min(span[1],span[3]):
            continue
        errors = np.maximum(*[np.abs(rows[:,i]-first[i]-span[i]*(rows[:,i+1]-first[i+1])/span[i+1]) for i in [0,2]])
        group = rows[errors<=max(5,.012*w)]
        if len(group)<4 or min(np.diff(group[:,1]).min(), np.diff(group[:,3]).min()) < .023*h:
            continue
        spacing=np.diff(group[:,1])
        if spacing.max()>spacing.min()*5.5:
            continue
        # A rope should continue into blue pool pixels on just the interior side.
        blue=[]
        for k,sign in [(0,-1),(2,1)]:
            counts=[]
            for row in group:
                x=int(row[k])+sign*9
                y=round(row[k+1])
                if x<4 or x>=w-4 or y<4 or y>=h-4: continue
                b,g,r=frame[y-4:y+5,x-4:x+5].astype(float).mean(axis=(0,1))
                counts.append(b-r)
            blue.append(float(np.median(counts)) if counts else -100)
        if max(blue)<45 or abs(blue[0]-blue[1])<14: continue
        wall=0 if blue[1]>blue[0] else 2
        # Refine the two transverse edges using all agreeing rope endpoints.
        edges=[]
        for k in (wall,2-wall):
            y=group[:,k+1]
            x=np.polyval(np.polyfit(y,group[:,k],1),y[[0,-1]])
            edges.append(np.column_stack((x,y[[0,-1]])))
        pts=np.vstack((edges[0][0],edges[1][0],edges[1][1],edges[0][1]))
        if np.any(pts<0) or np.any(pts>=[w,h]):continue
        result=dict(points=(pts/[w,h]).round(6).tolist(), ropes=len(group),
                    wall='left' if wall==0 else 'right', residual=round(float(np.median(errors[errors<=max(5,.012*w)])),2))
        if best is None or result['ropes']>best['ropes']:
            best=result
            consensus = group
    if best and probe is not None:
        x, y = probe
        left, top, right, bottom = consensus.T
        heights = top + (bottom-top)*(x-left)/(right-left)
        i = np.count_nonzero(heights < y)
        if not 0 < i < len(consensus):
            return
        pair = consensus[i-1:i+1]
        gaps = np.diff(heights)
        gap = gaps[i-1]
        if not max(12,.038*h) < gap < .45*h:
            return
        if min(y-heights[i-1],heights[i]-y) < max(4,.15*gap):
            return
        for n in (i-2,i):
            if 0 <= n < len(gaps) and gap > 1.8*gaps[n]:
                return
        if not (max(pair[:,0]) < x < min(pair[:,2])):
            pair = _visible_extension(frame, pair, x, best['wall'])
            if pair is None:
                return
        corners = pair.reshape(4,2)[[0,1,3,2]]
        if np.any(corners < 0) or np.any(corners >= [w,h]):
            return
        return dict(points=(corners/[w,h]).round(6).tolist())
    if best and not _transition_support(frame, consensus, best['wall']):
        return
    return best


# Broadcast crops often hide a wall or a mapped corner. Keep following the
# marked lane while both ropes still cross the picture.
OVERSCAN = 0.12


def _visible_area(corners, size):
    w, h = float(size[0]), float(size[1])
    frame = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    area, _ = cv.intersectConvexConvex(np.float32(corners), frame)
    return max(0.0, float(area))


def _visible_span(a, b, size):
    w, h = float(size[0]), float(size[1])
    samples = a + (b - a) * np.linspace(0, 1, 24)[:, None]
    inside = (samples[:, 0] >= 0) & (samples[:, 0] < w) & (samples[:, 1] >= 0) & (samples[:, 1] < h)
    if inside.sum() < 2:
        return 0.0
    vis = samples[inside]
    return float(np.linalg.norm(vis[-1] - vis[0]))


def _rope_spans(corners, size):
    pts = np.asarray(corners, dtype=np.float64)
    return (_visible_span(pts[0], pts[1], size), _visible_span(pts[3], pts[2], size))


def map_support(corners, size, seed=None):
    """Keep a calibrated lane map while its marked ropes remain visible."""
    pts = np.asarray(corners, dtype=np.float64)
    w, h = float(size[0]), float(size[1])
    if pts.shape != (4, 2) or not np.isfinite(pts).all():
        return
    if (np.any(pts < [-OVERSCAN * w, -OVERSCAN * h])
            or np.any(pts[:, 0] > w * (1 + OVERSCAN))
            or np.any(pts[:, 1] > h * (1 + OVERSCAN))):
        return
    if not cv.isContourConvex(np.float32(pts)):
        return
    full = float(cv.contourArea(np.float32(pts)))
    visible = _visible_area(pts, size)
    if full < 120 or visible < max(80.0, 0.40 * full):
        return
    spans = _rope_spans(pts, size)
    if min(spans) < 28:
        return
    if seed is not None:
        start = _rope_spans(seed, size)
        if any(span < 0.45 * base for span, base in zip(spans, start) if base >= 28):
            return
    partial = bool(np.any(pts < 0) or np.any(pts[:, 0] >= w) or np.any(pts[:, 1] >= h))
    return dict(partial=partial, visible=round(visible / full, 3))


def _mask_corners(corners):
    pts = np.asarray(corners, dtype=np.float64)
    # Truncate in-frame values the same way the earlier int32 cast did.
    # Round negatives so an estimated off-screen corner does not collapse toward 0.
    return np.int32(np.where(pts < 0, np.round(pts), np.trunc(pts)))


def features(gray,corners):
    h,w=gray.shape
    mask=np.zeros_like(gray)
    cv.fillConvexPoly(mask,_mask_corners(corners),255)
    mask=cv.dilate(mask,np.ones((49,49),np.uint8))
    # Skip lower-third clock graphics and scoreboard overlays.
    mask[int(h*.84):]=0
    mask[:int(h*.23),:int(w*.37)]=0
    return cv.goodFeaturesToTrack(gray,180,.008,8,mask=mask,blockSize=5)


def follow(gray, next_gray, corners, seed, reference):
    """Forward/backward tracks, robust affine fit and periodic checks against the seed."""
    if cv.absdiff(cv.resize(gray,(64,36)),cv.resize(next_gray,(64,36))).mean()>32:
        return None,'Scene change'
    pts=features(gray,corners)
    if pts is None or len(pts)<10:return None,'Too few pool details'
    opts=dict(winSize=(19,19),maxLevel=2)
    new,ok,err=cv.calcOpticalFlowPyrLK(gray,next_gray,pts,None,**opts)
    back,good,_=cv.calcOpticalFlowPyrLK(next_gray,gray,new,None,**opts)
    keep=(ok.ravel()>0)&(good.ravel()>0)&(err.ravel()<18)&(np.linalg.norm((back-pts)[:,0],axis=1)<1.1)
    a,b=pts[keep,0],new[keep,0]
    if len(a)<9:return None,'Lost stationary features'
    mat,agree=cv.estimateAffine2D(a,b,method=cv.RANSAC,ransacReprojThreshold=1.9,maxIters=500)
    if mat is None:return None,'No consistent camera motion'
    inliers=agree.ravel().astype(bool)
    n=int(inliers.sum())
    if n<9 or n<len(a)*.45:return None,'Conflicting motion'
    spread=cv.contourArea(cv.convexHull(a[inliers]))
    visible=max(_visible_area(corners, gray.shape[::-1]), 1.0)
    if spread<.21*visible:return None,'Features clustered together'
    if np.linalg.norm(mat[:,:2]-np.eye(2))>.11:return None,'Abrupt zoom or cut'
    projected=cv.transform(corners[None],mat)[0]
    # Relock to original texture to reduce accumulated pan drift.
    base,original=reference
    anchored=False
    if original is not None:
        transform=cv.getPerspectiveTransform(np.float32(base),np.float32(projected))
        pred=cv.perspectiveTransform(original,transform)
        located,status,cost=cv.calcOpticalFlowPyrLK(seed,next_gray,original,pred.copy(),
            flags=cv.OPTFLOW_USE_INITIAL_FLOW,**opts)
        valid=(status.ravel()>0)&(cost.ravel()<19)&(np.linalg.norm((located-pred)[:,0],axis=1)<7)
        if valid.sum()>=10:
            fit,inl=cv.estimateAffine2D(original[valid,0],located[valid,0],ransacReprojThreshold=2)
            if fit is not None and inl.sum()>=9 and cv.contourArea(cv.convexHull(original[valid,0][inl.ravel()>0]))>.25*max(_visible_area(base, gray.shape[::-1]), 1.0):
                refined=cv.transform(base[None],fit)[0]
                if np.max(np.linalg.norm(refined-projected,axis=1))<6:
                    projected=refined
                    anchored=True
    residual=np.linalg.norm(cv.transform(a[inliers][None],mat)[0]-b[inliers],axis=1)
    return dict(points=projected,inliers=n,features=len(a),anchored=anchored,
                residual=round(float(np.median(residual)),2)),None


def sized(frame):
    h,w=frame.shape[:2]
    ratio=min(1,640/max(w,h))
    return cv.resize(frame,(round(w*ratio),round(h*ratio)))


class LaneRegistration:
    """Track a measured five-metre wall band within one contiguous cap track.

    Each new wall detection is a fresh anchor. Optical flow can bridge a brief
    obscured transition only while it still matches the *original* pool texture.
    The client separately verifies shot boundaries, clock and wall orientation.
    """

    def __init__(self):
        self.wall = None

    def observe(self, frame, index, lane):
        if not lane:
            self.wall = None
            return
        direct = wall_view(frame)
        if direct:
            self.wall = dict(direct, seed=index)
            self.seed = self.previous = cv.cvtColor(frame, cv.COLOR_BGR2GRAY)
            self.index = index
            self.size = np.array(self.seed.shape[::-1])
            self.corners = np.asarray(direct["points"]) * self.size
            self.reference = None
            return self.wall
        if self.wall is None:
            return
        # In either direction, never cross a seek or a break in the cap track.
        if (abs(index - self.index) != 1 or abs(index - self.wall["seed"]) > 8
                or self.previous.shape != frame.shape[:2]):
            self.wall = None
            return
        gray = cv.cvtColor(frame, cv.COLOR_BGR2GRAY)
        if self.reference is None:
            self.reference = self.corners, features(self.seed, self.corners)
        fit, _ = follow(self.previous, gray, self.corners, self.seed, self.reference)
        if not fit or not fit["anchored"] or fit["residual"] > 1.5:
            self.wall = None
            return
        corners = fit.pop("points")
        support = map_support(corners, self.size, self.reference[0] if self.reference else self.corners)
        if not support:
            self.wall = None
            return
        self.previous, self.index, self.corners = gray, index, corners
        return {**self.wall, "points": (corners / self.size).round(6).tolist(),
                "flow": {**fit, **support}}


def register(cap, first, last, seed_index, points):
    """Track both directions within a bounded shot. Never extrapolate after a loss."""
    cap.set(cv.CAP_PROP_POS_FRAMES,first)
    frames=[]
    for _ in range(first,last):
        ok,frame=cap.read()
        if not ok:raise ValueError('Incomplete camera window')
        frames.append(cv.cvtColor(sized(frame),cv.COLOR_BGR2GRAY))
    seed=frames[seed_index-first]
    size=np.array(seed.shape[::-1])
    base=np.asarray(points,dtype=np.float64)*size
    if not cv.isContourConvex(np.float32(base)) or cv.contourArea(np.float32(base))<120:
        raise ValueError('Use four corners of a larger visible area.')
    ref=(base,features(seed,base))
    out=[]
    stops=[]
    for direction in [1,-1]:
        prev=seed
        corners=base
        unlocked=0
        stop='Shot or search boundary'
        for i in range(seed_index+direction,last if direction>0 else first-1,direction):
            current=frames[i-first]
            match,reason=follow(prev,current,corners,seed,ref)
            if not match:
                stop=reason
                break
            corners=match.pop('points')
            support=map_support(corners, size, base)
            if not support:
                stop='Visible lane left the picture'
                break
            unlocked=0 if match['anchored'] else unlocked+1
            if unlocked>8:
                stop='Lost original landmarks'
                break
            out.append(dict(f=i,points=(corners/size).round(6).tolist(),**match,**support))
            prev=current
        stops.append(stop)
    return dict(maps=sorted(out,key=lambda m:m['f']),stops=stops)
