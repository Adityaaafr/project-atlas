"""Draws the overlay: mask, contour, centroid, boxes, orientation arrow, status, prompt, FPS, grounding age."""

import math

import cv2
import numpy as np

import config

STATUS_COLORS = {'TRACKING': (60, 200, 60), 'REACQUIRING': (0, 200, 255), 'LOST': (40, 40, 230)}
MASK_COLOR = (255, 120, 0)
FONT = cv2.FONT_HERSHEY_SIMPLEX


def draw(result, description, avg_fps=None):
    """Return an annotated copy of result['frame']."""
    img = result['frame'].copy()
    mask = result['mask']
    if mask is not None:
        overlay = img.copy()
        overlay[mask > 0] = MASK_COLOR
        img = cv2.addWeighted(overlay, config.MASK_ALPHA, img, 1 - config.MASK_ALPHA, 0)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(img, contours, -1, (255, 255, 255), 2)
        x, y, w, h = result['bbox']
        cv2.rectangle(img, (x, y), (x + w, y + h), (0, 255, 255), 1)
        corners = np.array(result['oriented_bbox']['corners'], np.int32)
        cv2.polylines(img, [corners], True, (255, 0, 255), 1)
        _draw_centroid_and_arrow(img, result)
    else:
        _banner(img, 'TARGET NOT DETECTED' if result['status'] == 'LOST' else 'SEARCHING...')

    color = STATUS_COLORS.get(result['status'], (200, 200, 200))
    cv2.rectangle(img, (0, 0), (img.shape[1], 50), (0, 0, 0), -1)
    cv2.putText(img, result['status'], (8, 20), FONT, 0.6, color, 2)
    fps_text = f'FPS {result["fps_instant"]:.1f}' if result['fps_instant'] else 'FPS --'
    if avg_fps:
        fps_text += f' (avg {avg_fps:.1f})'
    age = result['vlm_sync_age_ms']
    age_text = f'VLM age {age / 1000:.1f}s' if age is not None else 'VLM age --'
    cv2.putText(img, f'{fps_text}  |  {age_text}  |  conf {result["confidence"]:.2f}', (150, 20), FONT, 0.5,
                (255, 255, 255), 1)
    gate = result.get('target_color')
    cv2.putText(img, f'prompt: {description}  |  colour gate: {gate or "off"}'[:100], (8, 42), FONT, 0.45,
                (220, 220, 220), 1)
    return img


def _draw_centroid_and_arrow(img, result):
    cx, cy = (int(round(v)) for v in result['centroid_px'])
    cv2.drawMarker(img, (cx, cy), (0, 0, 255), cv2.MARKER_CROSS, 18, 2)
    length = config.ARROW_LENGTH_FRAC * result['oriented_bbox']['size'][0]
    angle = math.radians(result['orientation_deg'])
    tip = (int(cx + length * math.cos(angle)), int(cy - length * math.sin(angle)))   # minus: screen y points down
    arrow_color = (160, 160, 160) if result['orientation_ambiguous'] else (0, 0, 255)
    cv2.arrowedLine(img, (cx, cy), tip, arrow_color, 2, tipLength=0.2)
    label = f'{result["orientation_deg"]:.0f} deg' + (' (ambiguous)' if result['orientation_ambiguous'] else '')
    cv2.putText(img, label, (cx + 8, cy + 18), FONT, 0.45, (255, 255, 255), 1)


def _banner(img, text):
    h, w = img.shape[:2]
    (tw, th), _ = cv2.getTextSize(text, FONT, 1.0, 2)
    x, y = (w - tw) // 2, h // 2
    cv2.rectangle(img, (x - 12, y - th - 12), (x + tw + 12, y + 12), (0, 0, 160), -1)
    cv2.putText(img, text, (x, y), FONT, 1.0, (255, 255, 255), 2)
