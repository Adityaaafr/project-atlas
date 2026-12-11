"""Sustained-FPS benchmark of the real pipeline on CPU.

Default input: the SYNTHETIC 640x480 sequence (visible / moving / occluded / absent / back), repeated.
Use --video to benchmark on any real clip instead. Frames are fed as fast as possible (no pacing, no sleeps);
grounding runs in its background thread with a simulated VLM latency, exactly as in a live run.
A short untimed warm-up waits for the first grounding answer so the timed run measures tracking, not an
idle LOST loop. The status counts in the report show what the timed frames were actually doing.

  py benchmarks/benchmark_fps.py                       (synthetic, 900 frames)
  py benchmarks/benchmark_fps.py --video clip.mp4 --prompt "the red mug"
"""

import argparse
import json
import os
import platform
import sys
import time
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent / 'tests'))
import render  # noqa: E402
import synthetic  # noqa: E402
from grounder import MockAdapter, VisionGrounder  # noqa: E402
from outputs import JSONL_FIELDS, _round  # noqa: E402
from pipeline import VisionPipeline  # noqa: E402

TARGET_FPS = 15.0


def cpu_name():
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DESCRIPTION\System\CentralProcessor\0')
        return winreg.QueryValueEx(key, 'ProcessorNameString')[0].strip()
    except (ImportError, OSError):
        return platform.processor() or 'unknown'


def load_frames(args):
    if args.video:
        cap = cv2.VideoCapture(args.video)
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        frames = []
        while len(frames) < args.frames:
            ok, frame = cap.read()
            if not ok:
                break
            frames.append(frame)
        cap.release()
        if not frames:
            sys.exit(f'cannot read {args.video}')
        return frames, fps, f'video {Path(args.video).name}'
    frames = [synthetic.render(i)[0] for i in range(synthetic.N_FRAMES)]
    return frames, synthetic.FPS, 'SYNTHETIC sequence (tests/synthetic.py)'


def stress_cases():
    """Two harder SYNTHETIC cases for the tracker alone: a target covering ~1/3 of the frame, and a
    LOST full-frame search in a cluttered scene full of red-ish blobs (the most expensive state)."""
    from segmenter_tracker import SegmenterTracker

    def timed_updates(tracker, make_frame, n, keep_lost=False):
        lat = []
        for i in range(1, n + 1):
            f = make_frame(i)
            t0 = time.monotonic()
            tracker.update(f, cv2.cvtColor(f, cv2.COLOR_BGR2HSV), cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), i / 30)
            lat.append((time.monotonic() - t0) * 1000.0)
            if keep_lost and tracker.status != 'LOST':
                tracker.drop_to_lost()
        lat = np.array(lat)
        return {'frames': n, 'mean_ms': round(float(lat.mean()), 2), 'p95_ms': round(float(np.percentile(lat, 95)), 2),
                'max_ms': round(float(lat.max()), 2), 'fps_equivalent': round(1000.0 / float(lat.mean()), 1)}

    def big_frame(i):                       # 420x250 px textured red box, drifting right 1 px/frame
        f = synthetic._BG.copy()
        m = np.zeros(f.shape[:2], np.uint8)
        cv2.fillPoly(m, [cv2.boxPoints(((300 + i * 0.5, 240), (420, 250), -10)).astype(np.int32)], 255)
        f[m > 0] = (30, 30, 210)
        f[::6][m[::6] > 0] = (40, 60, 170)
        return f

    def seeded(frame):
        tr = SegmenterTracker()
        m = cv2.inRange(frame, (25, 25, 160), (45, 65, 215))
        ys, xs = np.nonzero(m)
        tr.seed(frame, cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY),
                [int(xs.min()), int(ys.min()), int(np.ptp(xs)), int(np.ptp(ys))], 0.0)
        return tr

    out = {'large_target_tracking': timed_updates(seeded(big_frame(0)), big_frame, 300)}
    rng = np.random.default_rng(1)
    clutter = cv2.GaussianBlur(rng.integers(0, 255, (480, 640, 3), dtype=np.uint8), (5, 5), 0)
    for _ in range(120):
        x, y, w, h = (int(v) for v in (rng.integers(0, 600), rng.integers(0, 440), rng.integers(8, 60), rng.integers(8, 60)))
        red = rng.random() < 0.5
        color = (int(rng.integers(0, 80)), int(rng.integers(0, 80)), int(rng.integers(150, 255))) if red \
            else tuple(int(v) for v in rng.integers(0, 255, 3))
        cv2.rectangle(clutter, (x, y), (x + w, y + h), color, -1)
    tracker = seeded(synthetic.render(0)[0])
    tracker.drop_to_lost()
    out['cluttered_lost_search'] = timed_updates(tracker, lambda i: clutter, 200, keep_lost=True)
    return out


def run(frames, fps, prompt, n_frames, working_width, with_render, vlm_latency):
    grounder = VisionGrounder(MockAdapter(latency_s=vlm_latency))
    pipeline = VisionPipeline(grounder, working_width)
    # Warm-up (not timed): let the first grounding answer arrive so the timed run measures real tracking.
    # Only this harness waits; process_frame never does.
    pipeline.process_frame(frames[0], 0.0, prompt)
    grounder.wait_idle(vlm_latency + 5.0)
    pipeline.process_frame(frames[1 % len(frames)], 1 / fps, prompt)
    latencies, loop_times, statuses = [], [], []
    start = time.monotonic()
    for i in range(2, n_frames + 2):
        t0 = time.monotonic()
        frame = frames[i % len(frames)]                       # pre-decoded: measures processing, not disk
        result = pipeline.process_frame(frame, i / fps, prompt)
        if with_render:
            render.draw(result, prompt)
            json.dumps({k: _round(result.get(k)) for k in JSONL_FIELDS})
        latencies.append(result['latency_ms'])
        loop_times.append((time.monotonic() - t0) * 1000.0)
        statuses.append(result['status'])
    elapsed = time.monotonic() - start
    pipeline.close()
    lat, loop = np.array(latencies), np.array(loop_times)
    return {
        'frames': n_frames,
        'elapsed_s': round(elapsed, 3),
        'avg_fps': round(n_frames / elapsed, 1),
        'process_frame_latency_mean_ms': round(float(lat.mean()), 2),
        'process_frame_latency_p95_ms': round(float(np.percentile(lat, 95)), 2),
        'process_frame_latency_max_ms': round(float(lat.max()), 2),
        'loop_latency_mean_ms': round(float(loop.mean()), 2),
        'loop_latency_p95_ms': round(float(np.percentile(loop, 95)), 2),
        'status_counts': {s: statuses.count(s) for s in sorted(set(statuses))},
        'meets_15_fps': bool(n_frames / elapsed >= TARGET_FPS and 1000.0 / np.percentile(loop, 95) >= TARGET_FPS),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--video', help='benchmark on this clip instead of the synthetic sequence')
    ap.add_argument('--prompt', default='the red box')
    ap.add_argument('--frames', type=int, default=900)
    ap.add_argument('--working-width', type=int, default=640)
    ap.add_argument('--vlm-latency', type=float, default=1.0, help='simulated VLM latency (s), background thread')
    ap.add_argument('--output', default=str(HERE.parent / 'out' / 'benchmark.json'))
    args = ap.parse_args()

    frames, fps, source = load_frames(args)
    h, w = frames[0].shape[:2]
    info = {
        'input': source,
        'input_resolution': [w, h],
        'working_resolution': [args.working_width, int(round(h * args.working_width / w))],
        'cpu': cpu_name(),
        'logical_cpus': os.cpu_count(),
        'opencv': cv2.__version__,
        'opencv_threads': cv2.getNumThreads(),
        'python': platform.python_version(),
        'gpu_used': False,
        'simulated_vlm_latency_s': args.vlm_latency,
    }
    print(json.dumps(info, indent=2))
    results = {}
    for name, with_render in (('pipeline_only', False), ('pipeline_plus_render_and_json', True)):
        results[name] = run(frames, fps, args.prompt, args.frames, args.working_width, with_render, args.vlm_latency)
        r = results[name]
        print(f'\n[{name}] {r["frames"]} frames in {r["elapsed_s"]} s -> {r["avg_fps"]} FPS | '
              f'process_frame mean {r["process_frame_latency_mean_ms"]} ms, p95 {r["process_frame_latency_p95_ms"]} ms, '
              f'max {r["process_frame_latency_max_ms"]} ms | loop p95 {r["loop_latency_p95_ms"]} ms | '
              f'states {r["status_counts"]} | >=15 FPS: {"YES" if r["meets_15_fps"] else "NO"}')
    results['stress_tracker_only'] = stress_cases()
    for name, r in results['stress_tracker_only'].items():
        print(f'[stress: {name}] mean {r["mean_ms"]} ms, p95 {r["p95_ms"]} ms, max {r["max_ms"]} ms '
              f'(~{r["fps_equivalent"]} FPS)')
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps({'environment': info, 'results': results}, indent=2) + '\n')
    print(f'\nwrote {args.output}')


if __name__ == '__main__':
    main()
