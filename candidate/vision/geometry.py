"""Spatial measurements computed ONLY from a cleaned binary mask (never from the VLM box).

Orientation convention (orientation_deg):
  angle of the object's long (principal) axis, in degrees in [0, 180), measured from the image +x axis
  (pointing right), COUNTER-CLOCKWISE as seen on screen. 0 = horizontal, 90 = vertical.
  Computed from second-order central image moments (equivalent to PCA of the mask pixels).
  `orientation_ambiguous` is True when the shape is nearly circular/square (axis ratio < NEAR_CIRCULAR_RATIO),
  because the angle is then not meaningful.
"""

import math

import cv2
import numpy as np

import config


def measure_mask(mask):
    """Geometry of a binary mask (uint8, nonzero = object). Returns None for an empty/degenerate mask."""
    if mask is None:
        return None
    binary = (mask > 0).astype(np.uint8)
    m = cv2.moments(binary, binaryImage=True)
    area = m['m00']
    if area < 1:
        return None
    h, w = binary.shape
    cx, cy = m['m10'] / area, m['m01'] / area

    ys, xs = np.nonzero(binary)
    x0, y0 = int(xs.min()), int(ys.min())
    bbox = [x0, y0, int(xs.max()) - x0 + 1, int(ys.max()) - y0 + 1]   # tight [x, y, w, h]

    # Principal axis from central moments: theta is measured in image coordinates (y down) ...
    mu20, mu02, mu11 = m['mu20'] / area, m['mu02'] / area, m['mu11'] / area
    theta_img = 0.5 * math.atan2(2 * mu11, mu20 - mu02)
    # ... so flip the sign to get the counter-clockwise-on-screen convention, and wrap into [0, 180)
    orientation_deg = (-math.degrees(theta_img)) % 180.0
    spread = math.sqrt(((mu20 - mu02) / 2) ** 2 + mu11 ** 2)
    lam_major, lam_minor = (mu20 + mu02) / 2 + spread, (mu20 + mu02) / 2 - spread
    axis_ratio = math.sqrt(lam_major / lam_minor) if lam_minor > 1e-9 else float('inf')

    # Oriented (minimum-area) box around ALL outer contour points (the mask may be split by an occluder)
    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    (rcx, rcy), (rw, rh), rangle = cv2.minAreaRect(np.vstack(contours))
    corners = cv2.boxPoints(((rcx, rcy), (rw, rh), rangle))

    return {
        'centroid_px': [cx, cy],
        'centroid_norm': [cx / w, cy / h],
        'bbox': bbox,
        'oriented_bbox': {
            'center': [rcx, rcy],
            'size': [max(rw, rh), min(rw, rh)],          # [length, width]
            'corners': corners.tolist(),
        },
        'orientation_deg': orientation_deg,
        'orientation_ambiguous': axis_ratio < config.NEAR_CIRCULAR_RATIO,
        'axis_ratio': axis_ratio,
        'area_px': int(area),
        'area_pct': 100.0 * area / (w * h),
    }


def motion(prev_centroid, centroid, dt_s):
    """Displacement (px) and velocity (px/s) between two centroids. None if either is missing or dt is 0."""
    if prev_centroid is None or centroid is None:
        return None, None
    dx, dy = centroid[0] - prev_centroid[0], centroid[1] - prev_centroid[1]
    displacement = [dx, dy]
    if dt_s <= 0:
        return displacement, None
    return displacement, [dx / dt_s, dy / dt_s]


def box_iou(a, b):
    """IoU of two [x, y, w, h] boxes (0 if either is None)."""
    if a is None or b is None:
        return 0.0
    ax2, ay2, bx2, by2 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    iw = max(0, min(ax2, bx2) - max(a[0], b[0]))
    ih = max(0, min(ay2, by2) - max(a[1], b[1]))
    inter = iw * ih
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0
