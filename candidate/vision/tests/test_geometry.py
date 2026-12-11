"""Mask-geometry unit tests against exact ground truth on SYNTHETIC shapes.

Run:  py -m unittest discover -s tests -v      (from candidate/vision)
"""

import math
import os
import sys
import unittest

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import geometry  # noqa: E402

W, H = 640, 480


def rotated_rect_mask(center, size, angle_ccw_deg):
    """Filled rectangle; size = (long, short); angle counter-clockwise on screen from +x."""
    mask = np.zeros((H, W), np.uint8)
    # cv2's RotatedRect angle is clockwise in image coordinates -> negate
    corners = cv2.boxPoints((center, size, -angle_ccw_deg)).astype(np.float32)
    cv2.fillPoly(mask, [np.round(corners).astype(np.int32)], 255)
    return mask, corners


class RotatedRectangleTest(unittest.TestCase):
    def test_centroid_area_orientation_box(self):
        center, size, angle = (320.0, 240.0), (160.0, 60.0), 30.0
        mask, corners = rotated_rect_mask(center, size, angle)
        g = geometry.measure_mask(mask)

        self.assertAlmostEqual(g['centroid_px'][0], center[0], delta=0.5)
        self.assertAlmostEqual(g['centroid_px'][1], center[1], delta=0.5)
        self.assertAlmostEqual(g['centroid_norm'][0], center[0] / W, delta=0.002)
        self.assertAlmostEqual(g['centroid_norm'][1], center[1] / H, delta=0.002)
        exact_area = size[0] * size[1]
        self.assertLess(abs(g['area_px'] - exact_area) / exact_area, 0.03)       # pixelization only
        self.assertAlmostEqual(g['area_pct'], 100.0 * g['area_px'] / (W * H), places=6)
        self.assertAlmostEqual(g['orientation_deg'], angle, delta=0.5)
        self.assertFalse(g['orientation_ambiguous'])

        # tight axis-aligned box = extent of the drawn corners (+-1 px rasterization)
        xs, ys = corners[:, 0], corners[:, 1]
        x, y, w, h = g['bbox']
        self.assertLessEqual(abs(x - xs.min()), 1.5)
        self.assertLessEqual(abs(y - ys.min()), 1.5)
        self.assertLessEqual(abs((x + w) - xs.max()), 2.0)
        self.assertLessEqual(abs((y + h) - ys.max()), 2.0)

        # oriented box from minAreaRect recovers the true size
        length, width = g['oriented_bbox']['size']
        self.assertAlmostEqual(length, size[0], delta=2.0)
        self.assertAlmostEqual(width, size[1], delta=2.0)

    def test_angle_convention_over_range(self):
        for angle in (0.0, 15.0, 45.0, 89.0, 90.0, 120.0, 170.0):
            mask, _ = rotated_rect_mask((300.0, 250.0), (180.0, 50.0), angle)
            got = geometry.measure_mask(mask)['orientation_deg']
            diff = min(abs(got - angle), 180 - abs(got - angle))   # 0 and 180 are the same axis
            self.assertLess(diff, 0.6, f'angle {angle}: got {got}')


    def test_split_mask_oriented_box_covers_both_pieces(self):
        mask, _ = rotated_rect_mask((320.0, 240.0), (200.0, 60.0), 0.0)
        mask[:, 315:326] = 0                                  # an occluder cuts it in two
        length, width = geometry.measure_mask(mask)['oriented_bbox']['size']
        self.assertAlmostEqual(length, 200.0, delta=2.0)
        self.assertAlmostEqual(width, 60.0, delta=2.0)


class EllipseTest(unittest.TestCase):
    def test_ellipse(self):
        center, axes, angle = (250, 200), (100, 40), 40.0      # semi-axes in px; angle CCW on screen
        mask = np.zeros((H, W), np.uint8)
        cv2.ellipse(mask, center, axes, -angle, 0, 360, 255, -1)   # cv2.ellipse angle is clockwise in image coords
        g = geometry.measure_mask(mask)
        self.assertAlmostEqual(g['centroid_px'][0], center[0], delta=0.5)
        self.assertAlmostEqual(g['centroid_px'][1], center[1], delta=0.5)
        exact_area = math.pi * axes[0] * axes[1]
        self.assertLess(abs(g['area_px'] - exact_area) / exact_area, 0.02)
        self.assertAlmostEqual(g['orientation_deg'], angle, delta=0.5)
        self.assertAlmostEqual(g['axis_ratio'], axes[0] / axes[1], delta=0.05)

    def test_circle_is_flagged_ambiguous(self):
        mask = np.zeros((H, W), np.uint8)
        cv2.circle(mask, (320, 240), 50, 255, -1)
        g = geometry.measure_mask(mask)
        self.assertTrue(g['orientation_ambiguous'])
        self.assertAlmostEqual(g['centroid_px'][0], 320, delta=0.5)


class DegenerateTest(unittest.TestCase):
    def test_empty_and_none(self):
        self.assertIsNone(geometry.measure_mask(np.zeros((H, W), np.uint8)))
        self.assertIsNone(geometry.measure_mask(None))

    def test_single_pixel_and_line(self):
        mask = np.zeros((H, W), np.uint8)
        mask[10, 20] = 255
        g = geometry.measure_mask(mask)
        self.assertEqual(g['area_px'], 1)
        self.assertEqual(g['bbox'], [20, 10, 1, 1])
        self.assertEqual(g['centroid_px'], [20.0, 10.0])
        line = np.zeros((H, W), np.uint8)
        line[100, 50:150] = 255                          # 1-px-thick horizontal line
        g = geometry.measure_mask(line)
        self.assertAlmostEqual(g['orientation_deg'] % 180, 0.0, delta=0.5)
        self.assertFalse(g['orientation_ambiguous'])

    def test_motion(self):
        disp, vel = geometry.motion([10.0, 20.0], [13.0, 16.0], 0.5)
        self.assertEqual(disp, [3.0, -4.0])
        self.assertEqual(vel, [6.0, -8.0])
        self.assertEqual(geometry.motion(None, [1.0, 1.0], 0.1), (None, None))
        self.assertEqual(geometry.motion([0.0, 0.0], [1.0, 1.0], 0.0), ([1.0, 1.0], None))

    def test_box_iou(self):
        self.assertAlmostEqual(geometry.box_iou([0, 0, 10, 10], [5, 0, 10, 10]), 50 / 150)
        self.assertEqual(geometry.box_iou([0, 0, 10, 10], None), 0.0)


if __name__ == '__main__':
    unittest.main()
