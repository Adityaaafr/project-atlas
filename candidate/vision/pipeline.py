"""VisionPipeline.process_frame(frame, timestamp, description) -> result: the one core API.

Every input mode (video file, webcam, frame folder, tests, benchmark) calls this same function.
It never waits for the VLM: grounding requests are queued to a background thread and finished results are
picked up on a later frame.
"""

import time

import cv2

import config
import geometry
from color_words import resolve_color
from segmenter_tracker import LOST, REACQUIRING, TRACKING, SegmenterTracker


class VisionPipeline:
    def __init__(self, grounder, working_width=config.WORKING_WIDTH, target_color='auto'):
        """target_color: 'auto' (first colour word in the prompt), 'none' (no colour gate) or a colour name."""
        self.grounder = grounder
        self.working_width = working_width
        self.target_color_option = target_color
        self.target_color = None         # the colour actually enforced for the current description
        self.tracker = SegmenterTracker()
        self.description = None
        self.frame_idx = 0
        self._prev_call = None           # time.monotonic() of the previous call (instant FPS)
        self._prev_output = None         # (centroid, timestamp) of the previous frame, for displacement
        self._reset_grounding_state()

    def _reset_grounding_state(self):
        self.pending = {}                # request_id -> (frame, gray, timestamp, our bbox at that frame)
        self.last_request_t = None       # stream time of the last grounding request
        self.sync_t = None               # stream time of the frame behind the last accepted grounding
        self.disagreements = 0
        self.last_grounding = None       # last GroundingResult (for display / logs)
        self.grounding_event = ''

    # ------------------------------------------------------------------ core API

    def process_frame(self, frame, timestamp, description):
        """frame: BGR image; timestamp: seconds (stream time); description: plain-English target."""
        start = time.monotonic()
        if description != self.description:          # new prompt: forget the old target
            self.description = description
            self.target_color = resolve_color(self.target_color_option, description)
            self.tracker.reset(self.target_color)
            self._reset_grounding_state()

        frame = self._resize(frame)
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        seeded_now = self._apply_grounding_result(frame, gray, timestamp)
        if not seeded_now:
            self.tracker.update(frame, hsv, gray, timestamp)
        self._maybe_request_grounding(frame, gray, timestamp)

        result = self._build_result(frame, timestamp)
        now = time.monotonic()
        result['latency_ms'] = (now - start) * 1000.0
        result['fps_instant'] = 1.0 / (now - self._prev_call) if self._prev_call and now > self._prev_call else None
        self._prev_call = now
        self.frame_idx += 1
        return result

    def close(self):
        self.grounder.close()

    # ------------------------------------------------------------------ grounding (asynchronous)

    def _apply_grounding_result(self, frame, gray, t):
        """Use the newest finished VLM result, if any. Returns True if it re-seeded the tracker on this frame."""
        self.grounding_event = ''
        res = self.grounder.poll()
        if res is None:
            return False
        request = self.pending.pop(res.request_id, None)
        self.last_grounding = res
        if not res.ok:
            self.grounding_event = f'error: {res.error}'      # failed call: ignore, never invent a result
            return False
        if res.generation != self.tracker.generation or request is None:
            self.grounding_event = 'stale result ignored'     # asked about an older tracking state
            return False
        req_frame, req_gray, req_t, our_box_then = request
        tr = self.tracker

        if not res.found:
            if tr.status == REACQUIRING or (tr.status == TRACKING and self._disagree()):
                tr.drop_to_lost()
                self.grounding_event = 'VLM: not found -> LOST'
            else:
                self.grounding_event = 'VLM: not found'
            return False

        h, w = req_frame.shape[:2]
        x1, y1, x2, y2 = res.bbox_norm
        vlm_box = [int(x1 * w), int(y1 * h), max(1, int((x2 - x1) * w)), max(1, int((y2 - y1) * h))]

        if our_box_then is not None and geometry.box_iou(vlm_box, our_box_then) >= config.GROUND_DISAGREE_IOU:
            self.disagreements = 0
            self.sync_t = req_t
            tr.confirm()
            self.grounding_event = 'VLM agrees'
            return False

        if tr.status == TRACKING and our_box_then is not None:
            if not self._disagree():
                self.grounding_event = 'VLM disagrees (waiting for confirmation)'
                return False
            if t - req_t > config.GROUND_MAX_RESEED_AGE_S:
                self.grounding_event = 'VLM disagrees but result too old to re-seed'
                return False

        if not tr.seed(req_frame, req_gray, vlm_box, req_t):
            self.grounding_event = ('VLM box rejected: no ' + self.target_color + ' object in it' if self.target_color
                                    else 'VLM box given but GrabCut found no object: ignored')
            return False
        self.disagreements = 0
        self.sync_t = req_t
        self.grounding_event = 'seeded from VLM box'
        if req_t == t:
            return True                    # seeded on this very frame: mask is already current
        self.tracker.update(frame, cv2.cvtColor(frame, cv2.COLOR_BGR2HSV), gray, t)   # propagate to now
        return True

    def _disagree(self):
        """Count a VLM disagreement; True once there have been enough in a row to act on."""
        self.disagreements += 1
        return self.disagreements >= config.GROUND_DISAGREE_COUNT

    def _maybe_request_grounding(self, frame, gray, t):
        """Ask the VLM again when it is useful (start, periodic keyframe, low confidence, searching)."""
        if self.grounder.busy:
            return
        tr = self.tracker
        since = None if self.last_request_t is None else t - self.last_request_t
        if since is None:
            reason = 'start'
        elif tr.status != TRACKING and since >= config.GROUND_INTERVAL_SEARCH_S:
            reason = 'reacquire'
        elif tr.status == TRACKING and since >= config.GROUND_INTERVAL_TRACKING_S:
            reason = 'keyframe'
        elif (tr.status == TRACKING and tr.confidence < config.GROUND_LOW_CONFIDENCE
              and since >= config.GROUND_INTERVAL_SEARCH_S):
            reason = 'low_confidence'
        else:
            return
        our_box = tr.last_box if tr.mask is not None else None
        rid = self.grounder.request(frame, self.description, t, tr.generation, reason)
        if rid is not None:
            self.pending[rid] = (frame, gray, t, our_box)
            self.last_request_t = t

    # ------------------------------------------------------------------ output

    def _resize(self, frame):
        h, w = frame.shape[:2]
        if not self.working_width or w == self.working_width:
            return frame.copy()
        scale = self.working_width / w
        return cv2.resize(frame, (self.working_width, int(round(h * scale))), interpolation=cv2.INTER_AREA)

    def _build_result(self, frame, t):
        tr = self.tracker
        geo = geometry.measure_mask(tr.mask) if tr.mask is not None else None
        result = {
            'frame_idx': self.frame_idx,
            'timestamp_ms': t * 1000.0,
            'status': tr.status,
            'centroid_px': None, 'centroid_norm': None, 'bbox': None, 'oriented_bbox': None,
            'orientation_deg': None, 'orientation_ambiguous': None,
            'area_px': 0, 'area_pct': 0.0,
            'displacement_px': None, 'velocity_px_s': None,
            'confidence': 0.0,
            'vlm_sync_age_ms': None if self.sync_t is None else (t - self.sync_t) * 1000.0,
            'grounding_event': self.grounding_event,
            'target_color': self.target_color,
            'frame_size': [frame.shape[1], frame.shape[0]],
            'frame': frame,          # working-resolution frame (for rendering; not written to JSON)
            'mask': None,            # cleaned binary mask, or None when the target is not visible
        }
        if geo is not None:
            result.update({k: geo[k] for k in ('centroid_px', 'centroid_norm', 'bbox', 'oriented_bbox',
                                               'orientation_deg', 'orientation_ambiguous', 'area_px', 'area_pct')})
            result['confidence'] = tr.confidence
            result['mask'] = tr.mask
            if self._prev_output is not None:
                prev_c, prev_t = self._prev_output
                result['displacement_px'], result['velocity_px_s'] = geometry.motion(prev_c, geo['centroid_px'], t - prev_t)
            self._prev_output = (geo['centroid_px'], t)
        else:
            self._prev_output = None     # displacement is frame-to-frame: undefined right after a gap
        return result


__all__ = ['VisionPipeline', 'TRACKING', 'REACQUIRING', 'LOST']
