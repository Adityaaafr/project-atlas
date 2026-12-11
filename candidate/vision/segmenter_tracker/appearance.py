"""Colour appearance model: P(object | HSV colour), learned from the object mask vs the surrounding background.

back_project() turns an HSV image into a 0..255 "how object-like is this pixel" map in about a millisecond,
which is what lets the tracker re-find the object every frame without calling the VLM.
"""

import cv2
import numpy as np

import config
from segmenter_tracker.mask_ops import grow_box

_CHANNELS = [0, 1, 2]
_BINS = [config.HIST_H_BINS, config.HIST_S_BINS, config.HIST_V_BINS]
_RANGES = [0, 180, 0, 256, 0, 256]

# value -> flat bin index contribution for each channel (the histogram is stored H-major, then S, then V)
_VALUES = np.arange(256)
_H_TO_BIN = np.minimum(_VALUES * config.HIST_H_BINS // 180, config.HIST_H_BINS - 1) * config.HIST_S_BINS * config.HIST_V_BINS
_S_TO_BIN = (_VALUES * config.HIST_S_BINS // 256) * config.HIST_V_BINS
_V_TO_BIN = _VALUES * config.HIST_V_BINS // 256


class ColorModel:
    def __init__(self):
        self.obj_hist = None
        self.bg_hist = None
        self.ratio = None     # float32 histogram of P(object | colour) * 255, used for back-projection

    @property
    def ready(self):
        return self.ratio is not None

    def learn(self, hsv, mask, box, rate=1.0):
        """Update from an object mask and a background ring around `box`. rate=1 replaces, <1 blends (EMA)."""
        ring_box = grow_box(box, config.BACKGROUND_RING, hsv.shape, min_pad=8)
        bg_mask = np.zeros(mask.shape, np.uint8)
        x, y, w, h = ring_box
        bg_mask[y:y + h, x:x + w] = 255
        bg_mask[mask > 0] = 0
        obj = self._hist(hsv, mask)
        bg = self._hist(hsv, bg_mask)
        if obj is None:
            return
        if bg is None:
            bg = np.zeros_like(obj)
        if self.obj_hist is None or rate >= 1.0:
            self.obj_hist, self.bg_hist = obj, bg
        else:
            self.obj_hist = ((1 - rate) * self.obj_hist + rate * obj).astype(np.float32)
            self.bg_hist = ((1 - rate) * self.bg_hist + rate * bg).astype(np.float32)
        # Bayes with equal priors: P(obj | colour) = p(colour | obj) / (p(colour | obj) + p(colour | bg))
        self.ratio = (255.0 * self.obj_hist / (self.obj_hist + self.bg_hist + 1e-6)).astype(np.float32)
        self._lut = np.clip(self.ratio, 0, 255).astype(np.uint8).ravel()   # flat table: bin index -> 0..255

    def back_project(self, hsv):
        """0..255 object-likelihood image for an HSV image (or crop).

        Done with a NumPy lookup instead of cv2.calcBackProject, which returns all zeros for 3-D
        histograms in the OpenCV 5 build we tested. Each pixel's (H, S, V) is turned into its bin index
        and the ratio histogram is read at that index."""
        index = _H_TO_BIN[hsv[..., 0]] + _S_TO_BIN[hsv[..., 1]] + _V_TO_BIN[hsv[..., 2]]
        return self._lut[index]

    def similarity(self, hsv, mask):
        """How much the pixels under `mask` look like the learned object: 1 - Bhattacharyya distance (0..1)."""
        hist = self._hist(hsv, mask)
        if hist is None or self.obj_hist is None:
            return 0.0
        return 1.0 - cv2.compareHist(self.obj_hist, hist, cv2.HISTCMP_BHATTACHARYYA)

    @staticmethod
    def _hist(hsv, mask):
        if cv2.countNonZero(mask) == 0:
            return None
        hist = cv2.calcHist([hsv], _CHANNELS, mask, _BINS, _RANGES)
        total = hist.sum()
        return (hist / total).astype(np.float32) if total > 0 else None
