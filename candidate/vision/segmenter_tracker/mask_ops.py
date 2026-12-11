"""Binary-mask image processing: morphological cleaning, connected components, GrabCut segmentation."""

import cv2
import numpy as np

import config

_OPEN_K = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (config.MORPH_OPEN_KERNEL,) * 2)
_CLOSE_K = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (config.MORPH_CLOSE_KERNEL,) * 2)


def clean_mask(mask):
    """Morphological open (removes speckles) then close (fills small holes). Returns uint8 0/255."""
    binary = np.where(mask > 0, 255, 0).astype(np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, _OPEN_K)
    return cv2.morphologyEx(binary, cv2.MORPH_CLOSE, _CLOSE_K)


def components(mask):
    """Connected components larger than MIN_COMPONENT_AREA_PX: list of dicts (mask, area, centroid, bbox)."""
    n, labels, stats, centroids = cv2.connectedComponentsWithStats((mask > 0).astype(np.uint8), connectivity=8)
    found = []
    for i in range(1, n):
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area < config.MIN_COMPONENT_AREA_PX:
            continue
        x, y, w, h = (int(v) for v in stats[i, :4])
        found.append({'label': i, 'labels': labels, 'area': area,
                      'centroid': [float(centroids[i][0]), float(centroids[i][1])], 'bbox': [x, y, w, h]})
    return found


def component_mask(comp):
    """Full-size uint8 0/255 mask of one component returned by components()."""
    return np.where(comp['labels'] == comp['label'], 255, 0).astype(np.uint8)


def grow_box(box, frac, frame_shape, min_pad=0):
    """[x, y, w, h] grown by `frac` of its size on every side (at least min_pad px), clipped to the frame."""
    x, y, w, h = box
    pad_x, pad_y = max(min_pad, int(w * frac)), max(min_pad, int(h * frac))
    H, W = frame_shape[:2]
    x1, y1 = max(0, int(x - pad_x)), max(0, int(y - pad_y))
    x2, y2 = min(W, int(x + w + pad_x)), min(H, int(y + h + pad_y))
    return [x1, y1, max(0, x2 - x1), max(0, y2 - y1)]


def grabcut_from_box(frame_bgr, box):
    """Segment the object inside `box` ([x, y, w, h]) with GrabCut. Returns a full-size 0/255 mask (may be empty)."""
    roi = grow_box(box, config.GRABCUT_ROI_MARGIN, frame_bgr.shape, min_pad=4)
    rx, ry, rw, rh = roi
    if rw < 8 or rh < 8:
        return np.zeros(frame_bgr.shape[:2], np.uint8)
    crop, scale = _downscaled_crop(frame_bgr, roi)
    rect = (int((box[0] - rx) * scale), int((box[1] - ry) * scale),
            max(2, int(box[2] * scale)), max(2, int(box[3] * scale)))
    gc_mask = np.zeros(crop.shape[:2], np.uint8)
    try:
        cv2.grabCut(crop, gc_mask, rect, np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64),
                    config.GRABCUT_ITERATIONS, cv2.GC_INIT_WITH_RECT)
    except cv2.error:
        return np.zeros(frame_bgr.shape[:2], np.uint8)
    return _paste_foreground(gc_mask, roi, frame_bgr.shape)


def grabcut_refine(frame_bgr, mask):
    """Refine an existing mask with GrabCut (mask-initialised). Returns the refined full-size mask, or None on failure."""
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    box = [int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)]
    roi = grow_box(box, config.GRABCUT_ROI_MARGIN, frame_bgr.shape, min_pad=4)
    rx, ry, rw, rh = roi
    crop, scale = _downscaled_crop(frame_bgr, roi)
    small = cv2.resize(mask[ry:ry + rh, rx:rx + rw], (crop.shape[1], crop.shape[0]), interpolation=cv2.INTER_NEAREST)
    gc_mask = np.full(small.shape, cv2.GC_PR_BGD, np.uint8)
    gc_mask[cv2.dilate(small, _CLOSE_K) > 0] = cv2.GC_PR_FGD     # around the current mask: maybe object
    gc_mask[cv2.erode(small, _CLOSE_K) > 0] = cv2.GC_FGD         # deep inside the current mask: object
    gc_mask[[0, -1], :] = cv2.GC_BGD                              # ROI border: background
    gc_mask[:, [0, -1]] = cv2.GC_BGD
    if not (gc_mask == cv2.GC_FGD).any():
        return None
    try:
        cv2.grabCut(crop, gc_mask, None, np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64),
                    1, cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        return None
    return _paste_foreground(gc_mask, roi, frame_bgr.shape)


def _downscaled_crop(frame_bgr, roi):
    rx, ry, rw, rh = roi
    scale = min(1.0, config.GRABCUT_MAX_SIDE / max(rw, rh))
    crop = frame_bgr[ry:ry + rh, rx:rx + rw]
    if scale < 1.0:
        crop = cv2.resize(crop, (max(8, int(rw * scale)), max(8, int(rh * scale))), interpolation=cv2.INTER_AREA)
    return crop, crop.shape[1] / rw


def _paste_foreground(gc_mask, roi, frame_shape):
    rx, ry, rw, rh = roi
    fg = np.where((gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    full = np.zeros(frame_shape[:2], np.uint8)
    full[ry:ry + rh, rx:rx + rw] = cv2.resize(fg, (rw, rh), interpolation=cv2.INTER_NEAREST)
    return full
