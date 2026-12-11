"""Deterministic synthetic video for tests and the benchmark (clearly SYNTHETIC, not real footage).

Scene: textured background, a green distractor block, a gray occluder bar, and the target, a textured RED
rotated rectangle. Phases (by frame index, at FPS frames per second):
  visible  -> moving -> partly occluded -> absent (left the frame) -> back (re-enters)
"""

import math

import cv2
import numpy as np

W, H, FPS = 640, 480, 30.0
PHASES = {           # name: (first frame, last frame)
    'visible': (0, 29),
    'moving': (30, 69),
    'occluded': (70, 89),
    'absent': (90, 129),
    'back': (130, 179),
}
N_FRAMES = 180
TARGET_SIZE = (110, 60)          # long side, short side (px)
TARGET_ANGLE_DEG = 25.0          # counter-clockwise on screen


def phase_of(i):
    for name, (a, b) in PHASES.items():
        if a <= i <= b:
            return name
    return None


def _background():
    rng = np.random.default_rng(7)
    noise = rng.integers(90, 150, size=(H // 8, W // 8), dtype=np.uint8)
    base = cv2.resize(noise, (W, H), interpolation=cv2.INTER_CUBIC)
    bg = cv2.merge([base, (base * 0.95).astype(np.uint8), (base * 0.85).astype(np.uint8)])
    cv2.rectangle(bg, (470, 300), (560, 400), (40, 160, 40), -1)          # green distractor
    cv2.circle(bg, (90, 400), 40, (170, 90, 30), -1)                     # blue disc
    return bg


_BG = _background()


def target_center(i):
    """Ground-truth centre of the target, or None when it is absent."""
    if i <= 29:
        return (200.0, 200.0)
    if i <= 89:                           # moving right (continues through the occlusion)
        return (200.0 + (i - 29) * 4.0, 200.0 + 30 * math.sin((i - 29) / 12.0))
    if i <= 129:
        return None
    return (420.0 - (i - 130) * 2.0, 220.0)   # re-enters at a different place


def render(i):
    """Frame i (BGR uint8) and the ground-truth target mask."""
    frame = _BG.copy()
    gt = np.zeros((H, W), np.uint8)
    c = target_center(i)
    if c is not None:
        # cv2 RotatedRect angle is clockwise in image coords, so negate for counter-clockwise on screen
        box = cv2.boxPoints((c, TARGET_SIZE, -TARGET_ANGLE_DEG)).astype(np.int32)
        cv2.fillPoly(gt, [box], 255)
        texture = np.zeros_like(frame)
        texture[:] = (30, 30, 210)
        texture[::6, :] = (40, 60, 170)      # stripes give optical flow something to track
        frame[gt > 0] = texture[gt > 0]
    if phase_of(i) == 'occluded':
        x = 360 + (i - 70) * 3
        cv2.rectangle(frame, (x, 0), (x + 28, H), (128, 128, 128), -1)   # vertical bar crossing the target
        gt[:, x:x + 29] = 0
    return frame, gt


def frames():
    """Yield (frame, timestamp_s, ground_truth_mask, phase) for the whole sequence."""
    for i in range(N_FRAMES):
        frame, gt = render(i)
        yield frame, i / FPS, gt, phase_of(i)


def write_video(path):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), FPS, (W, H))
    for frame, _, _, _ in frames():
        writer.write(frame)
    writer.release()


if __name__ == '__main__':
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else 'samples/synthetic_red_box.mp4'
    write_video(out)
    print(f'wrote {out} ({N_FRAMES} frames, {W}x{H}, {FPS} fps, SYNTHETIC)')
