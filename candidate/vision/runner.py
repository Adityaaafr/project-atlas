"""Level 3 entry point: prompt-driven object segmentation and localization.

  py runner.py --prompt "the red coffee mug" --video path\\to\\video.mp4
  py runner.py --prompt "the red coffee mug" --live 0                 (webcam)
  py runner.py --prompt "the red coffee mug" --live path\\to\\frames\\  (folder of frames)

Grounding: --grounding-mode api (VISION_API_URL / VISION_API_KEY / VISION_MODEL from env or .env) or mock (offline).
"""

import argparse
import json
import sys
from pathlib import Path

import cv2

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))               # so `py candidate/vision/runner.py` works from any folder

import config                                # noqa: E402
from color_words import resolve_color        # noqa: E402
import render                                # noqa: E402
from grounder import ConfigError, VisionGrounder, make_adapter   # noqa: E402
from outputs import JsonlWriter, RunMetrics, VideoWriter         # noqa: E402
from pipeline import VisionPipeline                             # noqa: E402
from sources import VideoFileSource, open_live_source           # noqa: E402

WINDOW = 'Level 3 - prompt-driven segmentation (q to quit)'


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--prompt', required=True, help='plain-English description of the target object')
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument('--video', help='path to a complete video file')
    src.add_argument('--live', help='camera index (0), folder of frames, or stream URL (rtsp://, http://)')
    ap.add_argument('--output', default=str(HERE / 'out'), help='output folder (default: candidate/vision/out)')
    ap.add_argument('--sample-fps', type=float, default=None, help='process at most this many frames per second')
    ap.add_argument('--working-width', type=int, default=config.WORKING_WIDTH, help='processing width in px')
    ap.add_argument('--grounding-mode', choices=['api', 'mock'], default='api')
    ap.add_argument('--target-color', default='auto',
                    help='strict colour gate: auto (first colour word in the prompt, default), none, '
                         'or a colour: red orange yellow green cyan blue purple pink brown white black gray')
    ap.add_argument('--provider', choices=['auto', 'openai', 'gemini'], default='auto',
                    help='API format (auto: Gemini if the URL is generativelanguage.googleapis.com)')
    ap.add_argument('--mock-bbox', type=float, nargs=4, metavar=('X1', 'Y1', 'X2', 'Y2'),
                    help='mock mode: fixed normalized box instead of colour-word search')
    ap.add_argument('--no-display', action='store_true', help='do not open a preview window')
    ap.add_argument('--save-video', action='store_true', help='write annotated.mp4 to the output folder')
    ap.add_argument('--fast', action='store_true',
                    help='video file / frame folder: process as fast as possible instead of at the recording\'s frame rate')
    ap.add_argument('--max-frames', type=int, default=None, help='stop after this many frames')
    return ap.parse_args(argv)


def load_env():
    """Load candidate/vision/.env (and a .env in the current folder) if python-dotenv is installed."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(HERE / '.env')
    load_dotenv()


def main(argv=None):
    args = parse_args(argv)
    load_env()
    try:
        target_color = resolve_color(args.target_color, args.prompt)    # validates the option early
        adapter = make_adapter(args.grounding_mode, args.provider, args.mock_bbox)
        source = VideoFileSource(args.video, args.sample_fps, realtime=not args.fast) if args.video else open_live_source(args.live, args.sample_fps, realtime=not args.fast)
    except (ConfigError, FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 2

    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f'source: {source.name} | grounding: {adapter.name} | prompt: "{args.prompt}" | '
          f'colour gate: {target_color or "off"} | output: {out_dir}')

    pipeline = VisionPipeline(VisionGrounder(adapter), args.working_width, args.target_color)
    tracks = JsonlWriter(out_dir / 'tracks.jsonl')
    video_fps = args.sample_fps or getattr(source, 'fps', 30.0)
    video = VideoWriter(out_dir / 'annotated.mp4', video_fps) if args.save_video else None
    metrics = RunMetrics()
    display = not args.no_display
    last_status = None

    try:
        for frame, timestamp in source:
            result = pipeline.process_frame(frame, timestamp, args.prompt)
            metrics.add(result)
            tracks.write(result)
            if result['status'] != last_status or result['grounding_event']:
                print(f'[{result["frame_idx"]:5d} t={timestamp:7.2f}s] {result["status"]:<11} {result["grounding_event"]}')
                last_status = result['status']
            if video or display:
                annotated = render.draw(result, args.prompt, metrics.avg_fps)
                if video:
                    video.write(annotated)
                if display:
                    display = show(annotated)
                    if display == 'quit':
                        break
            if args.max_frames and metrics.frames >= args.max_frames:
                break
    except KeyboardInterrupt:
        print('interrupted')
    finally:
        source.close()
        tracks.close()
        if video:
            video.close()
        pipeline.close()
        if display:
            cv2.destroyAllWindows()

    summary = metrics.summary(pipeline.grounder)
    print('summary:', json.dumps(summary))
    print(f'wrote {out_dir / "tracks.jsonl"}' + (f' and {out_dir / "annotated.mp4"}' if video else ''))
    return 0


def show(image):
    """Live preview. Returns True to keep showing, 'quit' on q/Esc, False if this OpenCV has no GUI support."""
    try:
        cv2.imshow(WINDOW, image)
        key = cv2.waitKey(1) & 0xFF       # 1 ms: lets the window repaint, not a pacing sleep
    except cv2.error:
        print('note: this OpenCV build has no GUI (opencv-python-headless); preview disabled. '
              'Use --save-video, or pip install opencv-python for a window.')
        return False
    return 'quit' if key in (ord('q'), 27) else True


if __name__ == '__main__':
    sys.exit(main())
