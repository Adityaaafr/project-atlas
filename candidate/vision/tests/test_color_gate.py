"""Strict colour gate: when the prompt names a colour, no pixel of any other colour may ever be in the mask.

SYNTHETIC scenes (tests/synthetic.py): a red target, a green block and a blue disc on a grey textured background.
"""

import os
import sys
import unittest

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
import synthetic  # noqa: E402
from color_words import color_mask, find_color, resolve_color  # noqa: E402
from grounder import GroundingResult, MockAdapter, VisionGrounder  # noqa: E402
from pipeline import TRACKING, VisionPipeline  # noqa: E402
from segmenter_tracker import SegmenterTracker  # noqa: E402

GREEN_BLOCK = (470, 300, 560, 400)          # x1, y1, x2, y2 of the green distractor in synthetic.py


def run(adapter, prompt, target_color='auto'):
    grounder = VisionGrounder(adapter)
    pipeline = VisionPipeline(grounder, target_color=target_color)
    out = []
    for frame, t, gt, phase in synthetic.frames():
        r = pipeline.process_frame(frame, t, prompt)
        grounder.wait_idle(5.0)
        out.append((r, frame, gt))
    pipeline.close()
    return out


def wrong_colour_pixels(mask, frame, color):
    """Number of mask pixels that are NOT of `color`."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    return int(np.count_nonzero((mask > 0) & (color_mask(hsv, color) == 0)))


class ColorWordsTest(unittest.TestCase):
    def test_find_color(self):
        self.assertEqual(find_color('the green box'), 'green')
        self.assertEqual(find_color('The RED coffee mug near the left edge'), 'red')
        self.assertEqual(find_color('a grey wrench'), 'gray')
        self.assertEqual(find_color('the silver wrench'), 'gray')
        self.assertEqual(find_color('the red mug near the green plant'), 'red')     # first colour word wins
        self.assertIsNone(find_color('the person holding a backpack'))
        self.assertIsNone(find_color('a greenhouse'))                                # whole words only

    def test_resolve_option(self):
        self.assertEqual(resolve_color('auto', 'the blue cup'), 'blue')
        self.assertIsNone(resolve_color('none', 'the blue cup'))
        self.assertEqual(resolve_color('Green', 'the cup'), 'green')
        with self.assertRaises(ValueError):
            resolve_color('turquoise', 'the cup')

    def test_color_mask_separates_scene_colours(self):
        frame, gt = synthetic.render(0)
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        red, green = color_mask(hsv, 'red'), color_mask(hsv, 'green')
        self.assertGreater(np.count_nonzero(red[gt > 0]) / np.count_nonzero(gt), 0.99)   # target is all red
        self.assertEqual(np.count_nonzero(green[gt > 0]), 0)                             # and never green
        x1, y1, x2, y2 = GREEN_BLOCK
        self.assertEqual(np.count_nonzero(red[y1:y2, x1:x2]), 0)
        self.assertGreater(np.count_nonzero(green[y1:y2, x1:x2]), 0.95 * (x2 - x1) * (y2 - y1))


class GateInPipelineTest(unittest.TestCase):
    def test_green_prompt_never_detects_red(self):
        results = run(MockAdapter(latency_s=0.0), 'the green box')
        masks = [(r, f, gt) for r, f, gt in results if r['mask'] is not None]
        self.assertGreater(len(masks), 150)                           # it does track the green block
        for r, frame, gt in masks:
            self.assertEqual(r['target_color'], 'green')
            self.assertEqual(wrong_colour_pixels(r['mask'], frame, 'green'), 0, f'frame {r["frame_idx"]}')
            self.assertEqual(np.count_nonzero((r['mask'] > 0) & (gt > 0)), 0, 'mask touched the red target')

    def test_red_prompt_never_detects_green(self):
        results = run(MockAdapter(latency_s=0.0), 'the red box')
        x1, y1, x2, y2 = GREEN_BLOCK
        for r, frame, gt in results:
            if r['mask'] is not None:
                self.assertEqual(wrong_colour_pixels(r['mask'], frame, 'red'), 0, f'frame {r["frame_idx"]}')
                self.assertEqual(np.count_nonzero(r['mask'][y1:y2, x1:x2]), 0, 'mask touched the green block')

    def test_vlm_pointing_at_wrong_colour_is_rejected(self):
        """The 'VLM' returns the RED target's box although the prompt asks for green: never accepted."""
        class WrongObjectAdapter:
            name = 'wrong-object'

            def ground(self, frame, description):
                ys, xs = np.nonzero(synthetic.render(0)[1])
                h, w = frame.shape[:2]
                return GroundingResult(ok=True, found=True, confidence=0.95,
                                       bbox_norm=[xs.min() / w, ys.min() / h, xs.max() / w, ys.max() / h])
        results = run(WrongObjectAdapter(), 'the green box')
        events = {r['grounding_event'] for r, _, _ in results}
        self.assertIn('VLM box rejected: no green object in it', events)
        for r, _, _ in results:
            self.assertIsNone(r['mask'], f'frame {r["frame_idx"]}: a wrong-colour object was tracked')
            self.assertEqual(r['area_px'], 0)

    def test_gate_can_be_turned_off(self):
        grounder = VisionGrounder(MockAdapter(latency_s=0.0))
        pipeline = VisionPipeline(grounder, target_color='none')
        r = pipeline.process_frame(synthetic.render(0)[0], 0.0, 'the red box')
        self.assertIsNone(r['target_color'])
        pipeline.close()


class GateInTrackerTest(unittest.TestCase):
    def test_seed_box_covering_two_colours_keeps_only_the_named_one(self):
        """A loose box around a red object touching a green one: the mask must contain only red pixels."""
        frame = synthetic._BG.copy()
        frame[200:280, 200:300] = (30, 30, 210)              # red object
        frame[200:280, 300:360] = (40, 160, 40)              # green object touching it
        tracker = SegmenterTracker(target_color='red')
        self.assertTrue(tracker.seed(frame, cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), [190, 190, 180, 100], 0.0))
        self.assertEqual(wrong_colour_pixels(tracker.mask, frame, 'red'), 0)
        self.assertEqual(np.count_nonzero(tracker.mask[200:280, 300:360]), 0)
        for i in range(1, 30):                               # and it stays red-only while tracking
            tracker.update(frame, cv2.cvtColor(frame, cv2.COLOR_BGR2HSV), cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), i / 30)
            self.assertEqual(tracker.status, TRACKING)
            self.assertEqual(wrong_colour_pixels(tracker.mask, frame, 'red'), 0)


if __name__ == '__main__':
    unittest.main()
