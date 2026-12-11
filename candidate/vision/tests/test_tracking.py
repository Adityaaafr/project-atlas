"""SegmenterTracker state-machine tests on a SYNTHETIC sequence (no VLM, no threads).

The tracker is seeded once with the ground-truth box (standing in for a VLM answer), then driven frame by frame.
"""

import os
import sys
import unittest

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
import config  # noqa: E402
import synthetic  # noqa: E402
from segmenter_tracker import LOST, REACQUIRING, TRACKING, SegmenterTracker  # noqa: E402


def box_of(mask):
    ys, xs = np.nonzero(mask)
    return [int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)]


def step(tracker, frame, t):
    tracker.update(frame, cv2.cvtColor(frame, cv2.COLOR_BGR2HSV), cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), t)
    return tracker.status, tracker.mask


def seeded_tracker():
    frame, gt = synthetic.render(0)
    tracker = SegmenterTracker()
    assert tracker.seed(frame, cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), box_of(gt), 0.0)
    return tracker


def iou(a, b):
    a, b = a > 0, b > 0
    return (a & b).sum() / max(1, (a | b).sum())


class TrackerStateMachineTest(unittest.TestCase):
    def test_full_sequence_visible_moving_occluded_absent_back(self):
        tracker = seeded_tracker()
        statuses = {}
        for i in range(1, synthetic.N_FRAMES):
            frame, gt = synthetic.render(i)
            status, mask = step(tracker, frame, i / synthetic.FPS)
            phase = synthetic.phase_of(i)
            statuses.setdefault(phase, []).append(status)
            if phase in ('visible', 'moving', 'occluded'):
                self.assertEqual(status, TRACKING, f'frame {i} ({phase})')
                self.assertGreater(iou(mask, gt), 0.9, f'frame {i} ({phase})')
            if phase == 'absent':
                self.assertIsNone(mask, f'frame {i}: a mask appeared while the target is absent')

        absent = statuses['absent']
        # does not drop to LOST on the first missing frame ...
        self.assertEqual(absent[0], REACQUIRING)
        # ... but is LOST after MISSES_TO_LOST misses, and stays LOST while absent
        self.assertEqual(absent.index(LOST), config.MISSES_TO_LOST - 1)
        self.assertTrue(all(s == LOST for s in absent[config.MISSES_TO_LOST - 1:]))
        # comes back: LOST -> REACQUIRING -> TRACKING (CONFIRM_FRAMES hits) and stays TRACKING
        back = statuses['back']
        self.assertEqual(back[0], REACQUIRING)
        self.assertEqual(back[config.CONFIRM_FRAMES - 1], TRACKING)
        self.assertTrue(all(s == TRACKING for s in back[config.CONFIRM_FRAMES - 1:]))

    def test_single_noisy_frame_does_not_cause_lost(self):
        tracker = seeded_tracker()
        frame, _ = synthetic.render(1)
        step(tracker, frame, 1 / 30)
        blank = synthetic.render(100)[0]                     # target missing for ONE frame
        status, mask = step(tracker, blank, 2 / 30)
        self.assertEqual(status, REACQUIRING)
        self.assertIsNone(mask)
        statuses = [step(tracker, synthetic.render(i)[0], i / 30)[0] for i in range(3, 3 + config.CONFIRM_FRAMES)]
        self.assertEqual(statuses[-1], TRACKING)

    def test_lost_clears_stale_mask(self):
        tracker = seeded_tracker()
        blank = synthetic.render(100)[0]
        for i in range(1, config.MISSES_TO_LOST + 1):
            status, mask = step(tracker, blank, i / 30)
            self.assertIsNone(mask)
        self.assertEqual(status, LOST)
        self.assertIsNone(tracker.last_mask)                # never reused after LOST
        self.assertIsNone(tracker.last_box)

    def test_teleport_is_rejected(self):
        """A same-coloured blob far away in the next frame is NOT taken as the target (plausibility gate)."""
        tracker = seeded_tracker()
        frame, _ = synthetic.render(0)
        far = synthetic._BG.copy()
        far[400:460, 520:630] = (30, 30, 210)               # red block 350 px away, target itself gone
        status, mask = step(tracker, far, 1 / 30)
        self.assertIsNone(mask)
        self.assertEqual(status, REACQUIRING)

    def test_far_same_colour_distractor_is_ignored_while_tracking(self):
        tracker = seeded_tracker()
        for i in range(1, 10):
            frame, gt = synthetic.render(i)
            frame[400:460, 520:630] = (30, 30, 210)         # same-colour distractor elsewhere in the frame
            status, mask = step(tracker, frame, i / 30)
            self.assertEqual(status, TRACKING)
            self.assertGreater(iou(mask, gt), 0.9)

    def test_no_target_means_no_mask(self):
        tracker = SegmenterTracker()                        # never seeded: we do not know what to look for
        status, mask = step(tracker, synthetic.render(0)[0], 0.0)
        self.assertEqual(status, LOST)
        self.assertIsNone(mask)


if __name__ == '__main__':
    unittest.main()
