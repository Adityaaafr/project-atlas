"""End-to-end tests of process_frame() on a SYNTHETIC sequence with the offline mock grounder.

Most tests call grounder.wait_idle() after each frame so the asynchronous VLM answer arrives on the next
frame deterministically (test-only; the real loop never waits). test_never_blocks_on_slow_vlm does NOT
wait and checks that a slow VLM never slows a frame down.
"""

import os
import sys
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))
import synthetic  # noqa: E402
from grounder import GroundingResult, MockAdapter, VisionGrounder  # noqa: E402
from pipeline import LOST, REACQUIRING, TRACKING, VisionPipeline  # noqa: E402

PROMPT = 'the red box'


def run_sequence(adapter):
    grounder = VisionGrounder(adapter)
    pipeline = VisionPipeline(grounder)
    results = []
    for frame, t, gt, phase in synthetic.frames():
        r = pipeline.process_frame(frame, t, PROMPT)
        grounder.wait_idle(5.0)
        results.append((r, gt, phase))
    pipeline.close()
    return results


class PipelineSequenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = run_sequence(MockAdapter(latency_s=0.0))

    def test_tracks_while_visible_moving_occluded(self):
        for r, gt, phase in self.results[2:90]:          # frame 0 asks the VLM, frame 1 receives the answer
            self.assertEqual(r['status'], TRACKING, f'frame {r["frame_idx"]} ({phase})')
            iou = ((r['mask'] > 0) & (gt > 0)).sum() / ((r['mask'] > 0) | (gt > 0)).sum()
            self.assertGreater(iou, 0.9, f'frame {r["frame_idx"]}')
            self.assertAlmostEqual(r['orientation_deg'], synthetic.TARGET_ANGLE_DEG, delta=6.0)

    def test_no_mask_while_absent(self):
        for r, gt, phase in self.results:
            if phase == 'absent':
                self.assertIsNone(r['mask'])
                self.assertEqual(r['area_px'], 0)
                self.assertEqual(r['area_pct'], 0.0)
                self.assertIsNone(r['centroid_px'])
                self.assertIsNone(r['bbox'])
                self.assertIsNone(r['orientation_deg'])
                self.assertNotEqual(r['status'], TRACKING)

    def test_lost_then_reacquiring_then_tracking(self):
        statuses = [r['status'] for r, _, _ in self.results]
        # collapse repeats: e.g. [LOST, TRACKING, REACQUIRING, LOST, REACQUIRING, TRACKING]
        sequence = [s for i, s in enumerate(statuses) if i == 0 or s != statuses[i - 1]]
        self.assertEqual(sequence[-3:], [LOST, REACQUIRING, TRACKING], sequence)
        self.assertIn(LOST, [r['status'] for r, _, phase in self.results if phase == 'absent'])
        self.assertEqual(self.results[-1][0]['status'], TRACKING)

    def test_centroid_accuracy(self):
        errors = []
        for r, gt, phase in self.results:
            if r['mask'] is not None and phase in ('visible', 'moving', 'back'):
                ys, xs = np.nonzero(gt)
                errors.append(np.hypot(r['centroid_px'][0] - xs.mean(), r['centroid_px'][1] - ys.mean()))
        self.assertLess(max(errors), 2.0)

    def test_velocity_from_timestamps(self):
        # moving phase: x advances 4 px per frame at 30 fps -> about 120 px/s
        vx = [r['velocity_px_s'][0] for r, _, phase in self.results[40:65] if r['velocity_px_s']]
        self.assertAlmostEqual(float(np.median(vx)), 120.0, delta=10.0)


class FailingAdapter:
    name = 'failing'

    def ground(self, frame, description):
        raise TimeoutError('simulated API timeout')


class NotFoundAdapter:
    name = 'not-found'

    def ground(self, frame, description):
        return GroundingResult(ok=True, found=False, confidence=0.9, description='nothing matches')


class GroundingFailureTest(unittest.TestCase):
    def test_failing_api_never_produces_a_mask(self):
        for r, _, _ in run_sequence(FailingAdapter())[:40]:
            self.assertEqual(r['status'], LOST)
            self.assertIsNone(r['mask'])
            self.assertEqual(r['area_px'], 0)

    def test_not_found_never_produces_a_mask(self):
        for r, _, _ in run_sequence(NotFoundAdapter())[:40]:
            self.assertIsNone(r['mask'])

    def test_stale_result_is_ignored(self):
        grounder = VisionGrounder(MockAdapter(latency_s=0.0))
        pipeline = VisionPipeline(grounder)
        frame, t, _, _ = next(synthetic.frames())
        pipeline.process_frame(frame, t, PROMPT)               # request sent for "the red box"
        grounder.wait_idle(5.0)
        r = pipeline.process_frame(frame, t + 0.03, 'the blue disc')   # prompt changed before the answer is used
        self.assertEqual(r['grounding_event'], 'stale result ignored')
        self.assertIsNone(r['mask'])
        pipeline.close()


class NonBlockingTest(unittest.TestCase):
    def test_never_blocks_on_slow_vlm(self):
        slow = 0.5                                             # each VLM call takes 0.5 s
        grounder = VisionGrounder(MockAdapter(latency_s=slow))
        pipeline = VisionPipeline(grounder)
        latencies, statuses = [], []
        start, i = time.monotonic(), 0
        while time.monotonic() - start < 1.5:                 # feed frames as fast as possible for 1.5 s
            frame, _ = synthetic.render(i % 30)                # target visible and still (frames 0..29)
            r = pipeline.process_frame(frame, i / synthetic.FPS, PROMPT)
            latencies.append(r['latency_ms'])
            statuses.append(r['status'])
            i += 1
        pipeline.close()
        self.assertLess(max(latencies), slow * 1000 / 2, 'a frame waited for the VLM')
        self.assertIn(TRACKING, statuses, 'the VLM answer was never used')


if __name__ == '__main__':
    unittest.main()
