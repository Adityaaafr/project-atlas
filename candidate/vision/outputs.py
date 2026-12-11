"""Output writers (tracks.jsonl, annotated.mp4) and run metrics (monotonic clock)."""

import json
import time

import cv2
import numpy as np

# Keys written to tracks.jsonl, in this order. 'frame' and 'mask' (images) are never written.
JSONL_FIELDS = [
    'frame_idx', 'timestamp_ms', 'status', 'centroid_px', 'centroid_norm', 'bbox', 'oriented_bbox',
    'orientation_deg', 'orientation_ambiguous', 'area_px', 'area_pct', 'displacement_px', 'velocity_px_s',
    'confidence', 'fps_instant', 'latency_ms', 'vlm_sync_age_ms', 'grounding_event', 'target_color', 'frame_size',
]


class JsonlWriter:
    """One JSON object per frame, flushed after every line (so a crash or Ctrl+C keeps everything so far)."""

    def __init__(self, path):
        self.file = open(path, 'w', encoding='utf-8')

    def write(self, result):
        record = {key: _round(result.get(key)) for key in JSONL_FIELDS}
        self.file.write(json.dumps(record) + '\n')
        self.file.flush()

    def close(self):
        self.file.close()


class VideoWriter:
    """annotated.mp4 writer; opened lazily on the first frame so it knows the size."""

    def __init__(self, path, fps):
        self.path, self.fps, self.writer = str(path), fps, None

    def write(self, image):
        if self.writer is None:
            h, w = image.shape[:2]
            self.writer = cv2.VideoWriter(self.path, cv2.VideoWriter_fourcc(*'mp4v'), self.fps, (w, h))
        self.writer.write(image)

    def close(self):
        if self.writer is not None:
            self.writer.release()


class RunMetrics:
    """Throughput and latency, measured with time.monotonic()."""

    def __init__(self):
        self.start = time.monotonic()
        self.latencies_ms = []
        self.frames = 0

    def add(self, result):
        self.frames += 1
        self.latencies_ms.append(result['latency_ms'])

    @property
    def avg_fps(self):
        elapsed = time.monotonic() - self.start
        return self.frames / elapsed if elapsed > 0 else 0.0

    def summary(self, grounder=None):
        lat = np.array(self.latencies_ms) if self.latencies_ms else np.zeros(1)
        out = {
            'frames': self.frames,
            'avg_fps_loop': round(self.avg_fps, 2),                 # whole loop: capture + process + render + write
            'avg_fps_process_only': round(1000.0 / lat.mean(), 2) if lat.mean() > 0 else None,
            'latency_mean_ms': round(float(lat.mean()), 2),
            'latency_p95_ms': round(float(np.percentile(lat, 95)), 2),
            'latency_max_ms': round(float(lat.max()), 2),
        }
        if grounder is not None and grounder.last_latency_s is not None:
            out['last_grounding_latency_ms'] = round(grounder.last_latency_s * 1000.0, 1)
        return out


def _round(value):
    """JSON-friendly copy with floats rounded to 3 decimals (numpy types converted)."""
    if isinstance(value, (float, np.floating)):
        return round(float(value), 3)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (list, tuple)):
        return [_round(v) for v in value]
    if isinstance(value, dict):
        return {k: _round(v) for k, v in value.items()}
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    return value
