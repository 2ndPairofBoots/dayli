"""Synthetic tracking regressions. Ground-truth cap centres are known for each shot."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2 as cv
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


W, H = 240, 140
R = 8
CX, CY = 120, 70
POOL = (155, 91, 34)


def scene(*centers, background=POOL, offset=(0, 0, 0)):
    image = np.full((H, W, 3), background, dtype=np.uint8)
    for x, y in centers:
        # Same distinctive cap and goggles repeated on every athlete.
        image[y-R:y+R+1, x-R:x+R+1] = POOL
        cv.circle(image, (x,y), R-1, (76, 64, 170), -1)
        cv.line(image, (x-4,y-2), (x+1,y+4), (167, 151, 120), 2)
        cv.circle(image, (x+3,y-3), 1, (20, 35, 140), -1)
    return (image + np.array(offset, dtype=np.uint8)).astype(np.uint8)


def seed(f=0, x=CX, y=CY):
    return dict(f=f, head=[x/W,y/H], radius=R/W, both=True, medium="Above water",
                fixed=True, points=[[0.1,.5],[.9,.5]], a=0,b=50)


def run(images, anchor=None):
    rows = [{} for _ in images]
    server.pass_track(enumerate(images), anchor or seed(), rows, None)
    return rows


def near_rope(y, shift=0, ropes=True):
    image = np.full((360, 640, 3), (185, 125, 35), np.uint8)
    if ropes:
        for level in range(120 + shift, 241 + shift, 30):
            for x in range(40, 596, 10):
                shade = (35, 50, 180) if x < 130 else (155, 51, 17)
                cv.line(image, (x, level), (x+7, level), shade, 4)
    cv.circle(image, (320, y), 6, (90, 65, 190), -1)
    cv.line(image, (316, y-2), (321, y+4), (167, 151, 120), 2)
    return image


class FakeClip:
    def __init__(self, images):
        self.images = images

    def set(self, prop, index):
        assert prop == cv.CAP_PROP_POS_FRAMES
        self.index = index

    def read(self):
        image = self.images[self.index]
        self.index += 1
        return True, image

    def release(self):
        pass


def api(images, anchors, cuts=()):
    key = "test-identity-cycle"
    with patch.dict(server.clips, {key:len(images)}), \
            patch.object(server.cv, "VideoCapture", return_value=FakeClip(images)):
        res = server.app.test_client().post("/api/track",
            json=dict(key=key,anchors=anchors,cuts=cuts),headers={"X-SwimmerVision":"local"})
        assert res.status_code == 200, res.json
        return res.json


class IdentityCycle(unittest.TestCase):
    def test_matching_rival_inside_search_radius_cannot_change_rope_pair(self):
        # Both indistinguishable caps lie within one search step, 10 px
        # either side of a rope. This used to follow the other lane.
        target, rival = near_rope(170), near_rope(190)
        anchor = dict(f=2, head=[.5, 170/360], radius=16/640,
                      medium="Above water", autoLane=True, both=True)
        rows = api([rival, target, target, target, rival, target], [anchor])
        self.assertEqual([i for i, row in enumerate(rows) if row], [1, 2, 3])
        for i, gap in ((1, 0), (3, 4)):
            self.assertIn("laneGuide", rows[i])
            self.assertEqual(rows[i]["identityStops"], [{"frame":gap, "reason":"jump"}])

    def test_rope_veto_survives_missing_guide_and_local_recovery(self):
        target = near_rope(170)
        anchor = dict(f=0, head=[.5, 170/360], radius=16/640,
                      medium="Above water", autoLane=False)
        steps = [(np.array([320, 170]), .9, None), (None, 0, "occluded")]
        with patch.object(server, "_cap_step", side_effect=steps), \
                patch.object(server, "_local_recover", return_value=(np.array([320, 190]), .59)):
            rows = run([target, near_rope(170, ropes=False), near_rope(190, ropes=False)], anchor)
        self.assertNotIn("laneGuide", rows[0])
        self.assertIn("head", rows[1])
        self.assertFalse(rows[2])
        self.assertEqual(rows[1]["identityStops"], [{"frame":2, "reason":"jump"}])

    def test_lane_veto_follows_the_observed_ropes_during_a_pan(self):
        anchor = dict(f=0, head=[.5, 170/360], radius=16/640,
                      medium="Above water", autoLane=True)
        rows = run([near_rope(170 + i, i) for i in range(0, 25, 3)], anchor)
        for i, row in enumerate(rows):
            self.assertIn("laneGuide", row)
            self.assertAlmostEqual(row["head"][1] * 360, 170 + 3*i, delta=1)

    def test_same_cap_adjacent_lane_after_occlusion(self):
        start = scene((CX, CY))
        neighbor = scene((CX, CY+21))
        rows = run([start, start, neighbor, neighbor, start])
        self.assertTrue(all(not r for r in rows[2:]))
        self.assertEqual(rows[1]["identityStops"], [{"frame":2, "reason":"jump"}])

    def test_two_plausible_caps_do_not_break_tie_by_scan_order(self):
        rows = run([scene((CX,CY)), scene((CX-10,CY),(CX+10,CY))])
        self.assertFalse(rows[1])
        self.assertEqual(rows[0]["identityStops"], [{"frame":1, "reason":"ambiguous"}])

    def test_high_correlation_different_appearance(self):
        altered = scene((CX,CY))
        # Per-channel brightness shifts can keep normalized correlation at one.
        altered[CY-R:CY+R+1,CX-R:CX+R+1] += np.array([0,85,0],dtype=np.uint8)
        rows = run([scene((CX,CY)), altered])
        self.assertFalse(rows[1])
        self.assertEqual(rows[0]["identityStops"][0]["reason"], "appearance")

    def test_unmarked_camera_change_keeps_gap_even_with_matching_cap(self):
        rows = run([scene((CX,CY)),scene((CX,CY),background=(30,190,130))])
        self.assertFalse(rows[1])
        self.assertEqual(rows[0]["identityStops"][0]["reason"], "cut")

    def test_bidirectional_stops_at_anchor_leave_gap_until_reseed(self):
        clear = scene((CX,CY))
        hidden = scene()
        images = [clear,hidden,clear,hidden,clear,clear]
        rows = api(images,[seed(2),seed(5)])
        self.assertEqual([bool(r) for r in rows],[False,False,True,False,True,True])
        self.assertCountEqual(rows[2]["identityStops"],
            [{"frame":1,"reason":"occluded"},{"frame":3,"reason":"occluded"}])
        self.assertEqual(rows[4]["identityStops"],[{"frame":3,"reason":"occluded"}])
        self.assertEqual(rows[5]["origin"], "Manual")

    def test_bidirectional_pan_ignores_distant_twin_and_honors_cut(self):
        images = [scene((70+3*i, CY), (70+3*i, CY-22)) for i in range(25)]
        rows = api(images,[seed(11,x=103)], [3,21])
        self.assertEqual([i for i,r in enumerate(rows) if r],list(range(3,21)))
        for i in range(3,21):
            self.assertAlmostEqual(rows[i]["head"][0]*W,70+3*i,delta=.7)
            self.assertAlmostEqual(rows[i]["head"][1]*H,CY,delta=.7)
        self.assertEqual(rows[3]["identityStops"],[{"frame":2,"reason":"cut"}])
        self.assertEqual(rows[20]["identityStops"],[{"frame":21,"reason":"cut"}])

    def test_stops_are_not_reported_at_natural_clip_ends(self):
        rows = api([scene((CX+i,CY)) for i in range(7)], [seed(3,x=CX+3)])
        self.assertTrue(all("head" in row and "identityStops" not in row for row in rows))

    def test_stationary_texture_cannot_replace_a_hidden_cap(self):
        # A high-contrast static lane rope and flags dominate the outside
        # of a large selection. Only the cap disappears, not the background.
        background = np.random.default_rng(35).integers(0,255,(H,W,3),dtype=np.uint8)
        background[CY-11:CY+12,CX-11:CX+12] = POOL
        visible = background.copy()
        visible[CY-R:CY+R+1,CX-R:CX+R+1] = scene((CX,CY))[CY-R:CY+R+1,CX-R:CX+R+1]
        rows = run([visible, background],dict(seed(),radius=20/W))
        self.assertFalse(rows[1])
        self.assertEqual(rows[0]["identityStops"][0]["reason"],"occluded")

    def test_motion_proposal_does_not_enter_measurements_or_bridge_gap(self):
        clear = scene((CX,CY))
        pos = np.array([CX,CY])
        check = server._check_motion(clear,clear,pos,server.patch(clear,pos,R),np.zeros(2))
        self.assertIsNotNone(check)
        self.assertIsNone(server._check_motion(clear,scene(),pos,server.patch(clear,pos,R),np.zeros(2)))
        with patch.object(server,'_check_motion',return_value=check):
            rows = run([clear]*4 + [scene(),clear])
        stop = rows[3]['identityStops'][0]
        self.assertIn('candidate',stop)
        self.assertEqual(stop['frame'],4)
        self.assertFalse(rows[4] or rows[5])

    def test_reseed_clears_an_old_stop_if_the_gap_is_filled(self):
        # The later manual seed tracks backwards through an abrupt colour
        # change until it reaches a previously supported frame.
        change = scene((CX,CY),offset=(0,69,0))
        rows = api([scene((CX,CY)),change,change], [seed(0),seed(2)])
        self.assertTrue(all("head" in row and "identityStops" not in row for row in rows))
        self.assertEqual([r["seg"] for r in rows],[0,2,2])

    def test_local_recovery_follows_a_gradual_change_without_switching(self):
        images = []
        for i in range(8):
            image = scene((CX + i, CY))
            if i:
                # Shrink the visible cap so the original click weakens while
                # the previous frame still matches the same unique swimmer.
                rad = max(2, R - 1 - i // 2)
                cv.circle(image, (CX + i, CY), R, POOL, -1)
                cv.circle(image, (CX + i, CY), rad, (76, 64, 170), -1)
                cv.line(image, (CX + i - 3, CY - 1), (CX + i + 1, CY + 3), (167, 151, 120), 2)
            images.append(image)
        rows = run(images)
        tracked = [i for i, row in enumerate(rows) if row]
        self.assertGreaterEqual(len(tracked), 5)
        self.assertTrue(any(row.get("origin") == "Local match" for row in rows if row))
        for i in tracked:
            self.assertAlmostEqual(rows[i]["head"][0] * W, CX + i, delta=1.2)
            self.assertAlmostEqual(rows[i]["head"][1] * H, CY, delta=1.2)
            if rows[i]["origin"] == "Local match":
                self.assertLess(rows[i]["score"], 0.70)
                self.assertNotIn("d", rows[i])

    def test_ambiguous_seed_stop_does_not_recover_locally(self):
        rows = run([scene((CX, CY)), scene((CX - 10, CY), (CX + 10, CY))])
        self.assertFalse(rows[1])
        self.assertEqual(rows[0]["identityStops"][0]["reason"], "ambiguous")
        self.assertNotEqual(rows[0].get("origin"), "Local match")

    def test_local_recovery_cannot_bridge_a_hidden_gap(self):
        clear = scene((CX, CY))
        hidden = scene()
        rows = run([clear, clear, hidden, hidden, clear])
        self.assertTrue(rows[1])
        self.assertFalse(rows[2] or rows[3] or rows[4])
        self.assertEqual(rows[1]["identityStops"][0]["reason"], "occluded")

    def test_border_replication_is_not_new_support(self):
        start = scene((12,CY))
        shifted = cv.warpAffine(start,np.float32([[1,0,-6],[0,1,0]]),(W,H))
        rows = run([start,shifted],seed(x=12))
        self.assertFalse(rows[1])
        self.assertEqual(rows[0]["identityStops"][0]["reason"],"edge")


if __name__ == "__main__":
    unittest.main()
