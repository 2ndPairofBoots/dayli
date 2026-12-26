import sys
import unittest
from pathlib import Path

import cv2 as cv
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pool_vision import wall_view, register, map_support, _mask_corners


class Camera:
    def __init__(self, frames):
        self.frames = frames

    def set(self, _, frame):
        self.pos = int(frame)

    def read(self):
        image = self.frames[self.pos]
        self.pos += 1
        return True, image


class Vision(unittest.TestCase):
    def test_both_walls_and_missing_markers(self):
        pool = np.full((360,640,3),(190,120,30),np.uint8)
        pool[:,:85] = 70
        for i,y in enumerate(range(50,321,48)):
            cv.line(pool,(85,y),(204+i*10,y),(50,16,151),4)
            if i<3:
                self.assertIsNone(wall_view(pool))
        for view,wall in [(pool,'left'),(cv.flip(pool,1),'right')]:
            found=wall_view(view)
            self.assertEqual(found['wall'],wall)
            self.assertEqual(found['ropes'],6)
        self.assertIsNone(wall_view(np.full_like(pool,30)))

    def test_camera_cut_and_texture_loss(self):
        rng=np.random.default_rng(73)
        bg=rng.integers(0,255,(200,390,3),dtype=np.uint8)
        frames=[bg[:,k:k+360].copy() for k in range(15)]
        frames[10:]=[np.zeros_like(frames[0])]*5
        points=[[.18,.18],[.81,.18],[.81,.76],[.18,.76]]
        result=register(Camera(frames),0,len(frames),4,points)
        self.assertEqual([m['f'] for m in result['maps']],[0,1,2,3,5,6,7,8,9])
        for m in result['maps']:
            dx=(m['points'][0][0]-points[0][0])*360
            self.assertAlmostEqual(dx,4-m['f'],delta=.25)
            self.assertGreaterEqual(m['inliers'],9)
        self.assertEqual(result['stops'][0],'Scene change')
        self.assertEqual(register(Camera(frames),10,15,13,points)['maps'],[])

    def test_feature_mask_keeps_in_frame_truncation(self):
        corners = np.array([[10.9, 20.1], [80.2, 20.8], [80.7, 70.4], [-3.6, 70.9]])
        np.testing.assert_array_equal(_mask_corners(corners), [[10, 20], [80, 20], [80, 70], [-4, 70]])

    def test_partial_lane_continues_after_a_corner_leaves(self):
        rng=np.random.default_rng(19)
        bg=rng.integers(0,255,(200,520,3),dtype=np.uint8)
        for y in (68,138):
            cv.line(bg,(0,y),(519,y),(30,30,30),3)
        frames=[bg[:,k:k+360].copy() for k in range(72)]
        points=[[.12,.28],[.94,.28],[.94,.74],[.12,.74]]
        result=register(Camera(frames),0,len(frames),0,points)
        tracked=[m['f'] for m in result['maps']]
        self.assertGreater(len(tracked), 44)
        partial=[m for m in result['maps'] if m.get('partial')]
        self.assertTrue(partial)
        for m in partial:
            self.assertTrue(map_support(np.asarray(m['points'])*[360,200], [360,200], np.asarray(points)*[360,200]))
            dx=(m['points'][0][0]-points[0][0])*360
            self.assertAlmostEqual(dx, -m['f'], delta=.6)
        self.assertIn(result['stops'][0], ('Visible lane left the picture','Shot or search boundary','Lost original landmarks','Lost stationary features'))


if __name__ == '__main__':
    unittest.main()
