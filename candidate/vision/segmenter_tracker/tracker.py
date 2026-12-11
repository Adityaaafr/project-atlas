"""SegmenterTracker: keeps a pixel mask of ONE object across frames, using only fast local image processing.

The VLM never produces the mask. It only gives a box that SEEDS this tracker (GrabCut on that box).
After that, every frame:
  1. predict where the object moved (Lucas-Kanade optical flow on points inside the last mask,
     or constant velocity if flow is not available),
  2. look only in a search window around the prediction: colour back-projection -> threshold -> clean,
  3. pick the connected component that best matches the prediction and passes the plausibility gates
     (max jump, area ratio, colour-histogram similarity); anything else is a "miss",
  4. every RESEGMENT_INTERVAL_FRAMES frames, refine the mask with GrabCut and update the colour model.

States:  TRACKING --miss--> REACQUIRING --MISSES_TO_LOST misses--> LOST
         LOST --colour candidate (strict) or VLM seed--> REACQUIRING / TRACKING
         REACQUIRING --CONFIRM_FRAMES hits in a row (or VLM agrees)--> TRACKING
A miss never produces a mask: `self.mask` is None on any frame where nothing valid was found.

Strict colour gate: if `target_color` is set (e.g. 'green', from the prompt), every mask is intersected with
"pixels of that colour" at seeding, on every frame, at GrabCut refinement and in the LOST search. A pixel of any
other colour can never be part of the mask, and a VLM box around an object of another colour is rejected.
"""

import math

import cv2
import numpy as np

import config
from color_words import color_mask
from segmenter_tracker.appearance import ColorModel
from segmenter_tracker.mask_ops import clean_mask, component_mask, components, grabcut_from_box, grabcut_refine, grow_box

TRACKING, REACQUIRING, LOST = 'TRACKING', 'REACQUIRING', 'LOST'


class SegmenterTracker:
    def __init__(self, target_color=None):
        self.generation = 0          # bumped on every re-seed / loss; older VLM results are then ignored
        self.reset(target_color)

    # ------------------------------------------------------------------ public API

    def reset(self, target_color=None):
        """Forget the target completely (used when the description changes). target_color: colour name or None."""
        self.target_color = target_color
        self.color = ColorModel()
        self.status = LOST
        self.generation += 1
        self.good_area = None        # area while confidently TRACKING (used to judge re-acquisition candidates)
        self._clear_track()
        self.prev_gray, self.prev_t = None, None

    @property
    def has_target(self):
        """True once a VLM seed has taught us what the object looks like."""
        return self.color.ready

    def seed(self, frame, gray, box, t):
        """Start (or restart) tracking from a VLM box [x, y, w, h] on the frame that box was computed for.

        Returns True if GrabCut produced a usable mask. On failure nothing changes (we never invent a mask)."""
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        cut = grabcut_from_box(frame, box)
        if self.target_color:
            gated = cut & color_mask(hsv, self.target_color)
            if cv2.countNonZero(gated) < config.COLOR_SEED_MIN_FRACTION * max(1, cv2.countNonZero(cut)):
                return False                        # the object in the box is mostly another colour: not ours
            cut = gated
        raw = clean_mask(cut)
        bx, by, bw, bh = box
        inside = [c for c in components(raw)
                  if bx <= c['centroid'][0] <= bx + bw and by <= c['centroid'][1] <= by + bh
                  and c['area'] >= config.MIN_TARGET_AREA_PX]
        if not inside:
            return False
        best = max(inside, key=lambda c: c['area'])
        mask = component_mask(best)
        self.color.learn(hsv, mask, best['bbox'], rate=1.0)
        self.generation += 1
        self._clear_track()
        self.status = TRACKING                      # the VLM itself confirmed this object
        self._accept(mask, best, similarity=1.0, t=t)
        self.good_area = best['area']
        self.prev_gray, self.prev_t = gray, t       # the next update() propagates from this frame
        return True

    def confirm(self):
        """The VLM agrees with our current candidate: REACQUIRING -> TRACKING."""
        if self.status == REACQUIRING and self.last_mask is not None:
            self.status = TRACKING
            self.hits = 0

    def drop_to_lost(self):
        """The VLM says the object is not there (or we lost it): forget the track, keep the colour model."""
        self._clear_track()
        self.status = LOST
        self.generation += 1

    def update(self, frame, hsv, gray, t):
        """Process one frame. Afterwards self.mask is the object mask for THIS frame, or None."""
        self.mask, self.confidence = None, 0.0
        if self.has_target:
            if self.last_mask is not None:
                found = self._search_near_prediction(hsv, gray, t)
            else:
                found = self._search_whole_frame(hsv)
            self._advance_state(found, frame, hsv, t)
        self.prev_gray, self.prev_t = gray, t

    # ------------------------------------------------------------------ state machine

    def _advance_state(self, found, frame, hsv, t):
        if found is not None:
            comp, mask, similarity = found
            self._accept(mask, comp, similarity, t)
            self.misses = 0
            if self.status == TRACKING:
                rate = config.REFERENCE_AREA_RATE
                self.good_area = (1 - rate) * self.good_area + rate * comp['area'] if self.good_area else comp['area']
                self._maybe_refine(frame, hsv)
            elif self.status == LOST:
                self.status, self.hits = REACQUIRING, 1
            else:                                   # REACQUIRING
                self.hits += 1
                if self.hits >= config.CONFIRM_FRAMES:
                    self.status, self.hits = TRACKING, 0
            return
        self.hits = 0
        if self.status == TRACKING:
            self.status, self.misses = REACQUIRING, 1
        elif self.status == REACQUIRING:
            self.misses += 1
        if self.status == REACQUIRING and self.misses >= config.MISSES_TO_LOST:
            self.drop_to_lost()

    def _clear_track(self):
        """Drop everything about the current track (stale masks are never reused)."""
        self.mask = None
        self.last_mask = None
        self.last_centroid = None
        self.last_box = None
        self.last_area = None
        self.last_t = None
        self.velocity = (0.0, 0.0)
        self.confidence = 0.0
        self.misses = 0
        self.hits = 0
        self.frames_since_refine = 0

    def _accept(self, mask, comp, similarity, t):
        """Store a valid mask for this frame and update the motion estimate."""
        cx, cy = comp['centroid']
        if self.last_centroid is not None and t > self.last_t:
            dt = t - self.last_t
            new_v = ((cx - self.last_centroid[0]) / dt, (cy - self.last_centroid[1]) / dt)
            self.velocity = (0.5 * (self.velocity[0] + new_v[0]), 0.5 * (self.velocity[1] + new_v[1]))
        area_ratio = comp['area'] / self.last_area if self.last_area else 1.0
        self.confidence = max(0.0, min(1.0, similarity)) * min(area_ratio, 1.0 / area_ratio)
        self.mask = mask
        self.last_mask, self.last_centroid, self.last_box = mask, [cx, cy], comp['bbox']
        self.last_area, self.last_t = comp['area'], t

    # ------------------------------------------------------------------ searching

    def _max_jump(self, dt, frame_shape):
        """Largest believable centroid movement (px) in `dt` seconds."""
        diag = math.hypot(frame_shape[0], frame_shape[1])
        return max(config.MAX_JUMP_MIN_PX, config.MAX_JUMP_FRAC_PER_S * diag * dt)

    def _search_near_prediction(self, hsv, gray, t):
        """Find the object near where it should be. Returns (component, full mask, similarity) or None."""
        dt = max(t - self.last_t, 1e-3)
        max_jump = self._max_jump(dt, hsv.shape)
        just_seen = self.last_t == self.prev_t      # the previous frame had a valid mask
        shift = self._flow_shift(gray) if just_seen else None
        if shift is None:
            shift = (self.velocity[0] * dt, self.velocity[1] * dt)
        px, py, pw, ph = self.last_box
        pred_box = [px + shift[0], py + shift[1], pw, ph]
        window = grow_box(pred_box, config.SEARCH_MARGIN, hsv.shape, min_pad=max_jump)
        wx, wy, ww, wh = window
        if ww < 2 or wh < 2:
            return None

        prob = self.color.back_project(hsv[wy:wy + wh, wx:wx + ww])
        cand = clean_mask(self._gate(prob >= config.BACKPROJ_THRESHOLD, hsv[wy:wy + wh, wx:wx + ww]))
        if just_seen:
            # Leak guard: the object cannot grow far beyond where it was predicted in one frame
            pred = _translate(self.last_mask, shift)[wy:wy + wh, wx:wx + ww]
            k = max(3, int(config.LEAK_DILATE_FRAC * max(pw, ph)) | 1)
            cand &= cv2.dilate(pred, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
            pred_crop = pred
        else:
            pred_crop = None

        pieces = components(cand)
        for comp in pieces:                        # crop coordinates -> frame coordinates
            comp['centroid'] = [comp['centroid'][0] + wx, comp['centroid'][1] + wy]
            comp['bbox'] = [comp['bbox'][0] + wx, comp['bbox'][1] + wy, comp['bbox'][2], comp['bbox'][3]]

        if pred_crop is not None:
            # An occluder can split the object into pieces: keep together every piece lying on the prediction.
            on_prediction = [c for c in pieces if cv2.countNonZero(component_mask(c) & pred_crop) > 0]
            if on_prediction:
                crop_mask = np.zeros_like(cand)
                for c in on_prediction:
                    crop_mask |= component_mask(c)
                pieces = [_stats(crop_mask, wx, wy)]

        best = None
        pred_cx, pred_cy = self.last_centroid[0] + shift[0], self.last_centroid[1] + shift[1]
        for comp in pieces:
            if not self._plausible(comp, max_jump, self.last_area, (config.AREA_RATIO_MIN, config.AREA_RATIO_MAX)):
                continue                           # cheap checks first, before building the mask
            crop_mask = component_mask(comp)
            similarity = self.color.similarity(hsv[wy:wy + wh, wx:wx + ww], crop_mask)
            if similarity < config.APPEARANCE_MIN_SIMILARITY:
                continue
            dist = math.hypot(comp['centroid'][0] - pred_cx, comp['centroid'][1] - pred_cy)
            if best is None or dist < best[0]:      # nearest to the predicted position wins
                best = (dist, comp, crop_mask, similarity)
        if best is None:
            return None
        _, comp, crop_mask, similarity = best
        full = np.zeros(hsv.shape[:2], np.uint8)
        full[wy:wy + wh, wx:wx + ww] = crop_mask
        return comp, full, similarity

    def _search_whole_frame(self, hsv):
        """LOST: look everywhere for a blob that strongly matches the colour model (needs confirming later)."""
        prob = self.color.back_project(hsv)
        cand = clean_mask(self._gate(prob >= config.BACKPROJ_THRESHOLD, hsv))
        best = None
        for comp in components(cand):
            if not self._plausible(comp, None, self.good_area, config.LOCAL_REACQ_AREA_RATIO):
                continue
            mask = component_mask(comp)
            similarity = self.color.similarity(hsv, mask)
            if similarity >= config.LOCAL_REACQ_MIN_SIMILARITY and (best is None or similarity > best[2]):
                best = (comp, mask, similarity)
        return best

    def _gate(self, candidate, hsv):
        """Strict colour gate: keep only candidate pixels of the target colour (no-op if no colour was named)."""
        candidate = np.where(candidate > 0, 255, 0).astype(np.uint8)
        if self.target_color:
            candidate &= color_mask(hsv, self.target_color)
        return candidate

    def _plausible(self, comp, max_jump, ref_area, area_range):
        """Plausibility gates: minimum size, no teleport, no sudden size change."""
        if comp['area'] < config.MIN_TARGET_AREA_PX:
            return False
        if max_jump is not None and self.last_centroid is not None:
            jump = math.hypot(comp['centroid'][0] - self.last_centroid[0], comp['centroid'][1] - self.last_centroid[1])
            if jump > max_jump:
                return False
        if ref_area:
            ratio = comp['area'] / ref_area
            if not area_range[0] <= ratio <= area_range[1]:
                return False
        return True

    def _flow_shift(self, gray):
        """Median Lucas-Kanade motion of feature points inside the last mask, or None if too few points."""
        if self.prev_gray is None or self.prev_gray.shape != gray.shape:
            return None
        x, y, w, h = grow_box(self.last_box, config.SEARCH_MARGIN, gray.shape,
                              min_pad=config.MAX_JUMP_MIN_PX)
        prev_crop, cur_crop = self.prev_gray[y:y + h, x:x + w], gray[y:y + h, x:x + w]
        pts = cv2.goodFeaturesToTrack(prev_crop, config.FLOW_MAX_POINTS, config.FLOW_QUALITY,
                                      config.FLOW_MIN_DISTANCE, mask=self.last_mask[y:y + h, x:x + w])
        if pts is None or len(pts) < config.FLOW_MIN_POINTS:
            return None
        new_pts, status, _ = cv2.calcOpticalFlowPyrLK(
            prev_crop, cur_crop, pts, None, winSize=(config.FLOW_WIN_SIZE, config.FLOW_WIN_SIZE),
            maxLevel=config.FLOW_PYR_LEVELS)
        good = status.ravel() == 1
        if good.sum() < config.FLOW_MIN_POINTS:
            return None
        motion = (new_pts[good] - pts[good]).reshape(-1, 2)
        dx, dy = np.median(motion, axis=0)
        return float(dx), float(dy)

    def _maybe_refine(self, frame, hsv):
        """Every N tracked frames: GrabCut refinement of the mask, then update the colour model from it."""
        self.frames_since_refine += 1
        if self.frames_since_refine < config.RESEGMENT_INTERVAL_FRAMES:
            return
        self.frames_since_refine = 0
        refined = grabcut_refine(frame, self.mask)
        if refined is None:
            return
        # keep every refined piece that overlaps the current mask (the object may be split by an occluder)
        mask = np.zeros_like(self.mask)
        for c in components(clean_mask(self._gate(refined, hsv))):
            piece = component_mask(c)
            if cv2.countNonZero(piece & self.mask) > 0:
                mask |= piece
        best = _stats(mask, 0, 0) if cv2.countNonZero(mask) else None
        if best is None or best['area'] < config.MIN_TARGET_AREA_PX:
            return
        ratio = best['area'] / self.last_area
        if not config.AREA_RATIO_MIN <= ratio <= config.AREA_RATIO_MAX:
            return                                   # GrabCut went wrong: keep the tracked mask
        self.color.learn(hsv, mask, best['bbox'], rate=config.HIST_LEARN_RATE)
        self.mask = self.last_mask = mask
        self.last_centroid, self.last_box, self.last_area = best['centroid'], best['bbox'], best['area']


def _translate(mask, shift):
    """Shift a mask by (dx, dy) pixels (areas moved off-frame are dropped)."""
    m = np.float32([[1, 0, shift[0]], [0, 1, shift[1]]])
    return cv2.warpAffine(mask, m, (mask.shape[1], mask.shape[0]), flags=cv2.INTER_NEAREST)


def _stats(crop_mask, ox, oy):
    """Component-like dict (area, centroid, bbox in frame coordinates) for a merged crop mask."""
    m = cv2.moments(crop_mask, binaryImage=True)
    x, y, w, h = cv2.boundingRect(crop_mask)
    labels = (crop_mask > 0).astype(np.int32)
    return {'label': 1, 'labels': labels, 'area': int(m['m00']),
            'centroid': [m['m10'] / m['m00'] + ox, m['m01'] / m['m00'] + oy], 'bbox': [x + ox, y + oy, w, h]}
