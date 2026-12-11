"""Frame sources. Each one is an iterator of (frame_bgr, timestamp_seconds).

To add a new input (HTTP MJPEG, socket, ROS topic ...), write one more small class with the same
__iter__ / close() shape; nothing in the pipeline needs to change.
"""

import time
from pathlib import Path

import cv2

IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.bmp', '.tif', '.tiff', '.webp'}
DEFAULT_FOLDER_FPS = 30.0


class VideoFileSource:
    """A complete video file. Timestamps come from the file (stream time), so results do not depend on CPU speed.

    realtime=True (default) releases each frame when its timestamp is due, so a file behaves like a live
    camera and slow VLM answers arrive while the video is still playing. The wait happens here, in the
    source; process_frame itself never sleeps or waits for the VLM. realtime=False processes as fast as
    the CPU allows (batch mode)."""

    def __init__(self, path, sample_fps=None, realtime=True):
        self.cap = cv2.VideoCapture(str(path))
        if not self.cap.isOpened():
            raise FileNotFoundError(f'cannot open video file: {path}')
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or DEFAULT_FOLDER_FPS
        self.sample_fps = sample_fps
        self.realtime = realtime
        self.name = f'video {Path(path).name}' + ('' if realtime else ' (fast, not paced)')

    def __iter__(self):
        index, next_t, start = 0, 0.0, None
        while True:
            ok, frame = self.cap.read()
            if not ok:
                return
            t = index / self.fps
            index += 1
            if self.sample_fps and t + 1e-9 < next_t:     # skip frames to sample at --sample-fps
                continue
            next_t = t + (1.0 / self.sample_fps if self.sample_fps else 0.0)
            if self.realtime:
                start = _wait_until_due(start, t)
            yield frame, t

    def close(self):
        self.cap.release()


class CameraSource:
    """A live camera (webcam index). Timestamps are the monotonic clock at capture time."""

    def __init__(self, index, sample_fps=None):
        self.cap = cv2.VideoCapture(int(index))
        if not self.cap.isOpened():
            raise RuntimeError(f'cannot open camera {index}')
        self.sample_fps = sample_fps
        self.name = f'camera {index}'

    def __iter__(self):
        start, next_t = time.monotonic(), 0.0
        while True:
            ok, frame = self.cap.read()
            if not ok:
                return
            t = time.monotonic() - start
            if self.sample_fps and t < next_t:            # drop frames instead of sleeping
                continue
            next_t = t + (1.0 / self.sample_fps if self.sample_fps else 0.0)
            yield frame, t

    def close(self):
        self.cap.release()


class FrameFolderSource:
    """A folder of images, processed in file-name order like a live frame-by-frame stream.

    Timestamps are index / fps, using --sample-fps if given (default 30). Paced like a video file unless realtime=False."""

    def __init__(self, folder, sample_fps=None, realtime=True):
        self.paths = sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in IMAGE_EXTENSIONS)
        if not self.paths:
            raise FileNotFoundError(f'no images found in folder: {folder}')
        self.fps = sample_fps or DEFAULT_FOLDER_FPS
        self.realtime = realtime
        self.name = f'frames {Path(folder).name}'

    def __iter__(self):
        start = None
        for index, path in enumerate(self.paths):
            frame = cv2.imread(str(path))
            if frame is None:
                print(f'warning: skipping unreadable image {path}')
                continue
            t = index / self.fps
            if self.realtime:
                start = _wait_until_due(start, t)
            yield frame, t

    def close(self):
        pass


def _wait_until_due(start, t):
    """Release a recorded frame when its timestamp is due (so recordings behave like a live feed).

    `start` is the monotonic time of t=0 (None on the first frame). Returns it for the next call."""
    if start is None:
        return time.monotonic() - t
    due_in = t - (time.monotonic() - start)
    if due_in > 0:
        time.sleep(due_in)
    return start


def open_live_source(spec, sample_fps=None, realtime=True):
    """--live accepts a camera index (e.g. 0), a folder of frames, or a stream URL (rtsp://, http://...)."""
    if str(spec).isdigit():
        return CameraSource(int(spec), sample_fps)
    if Path(spec).is_dir():
        return FrameFolderSource(spec, sample_fps, realtime)
    if '://' in str(spec):
        return StreamSource(spec, sample_fps)
    raise ValueError(f'--live expects a camera index, a frame folder or a stream URL, got {spec!r}')


class StreamSource(CameraSource):
    """A network stream OpenCV can open (rtsp://, http:// MJPEG ...). Same behaviour as a camera."""

    def __init__(self, url, sample_fps=None):  # noqa: super().__init__ expects an index, so open the URL here
        self.cap = cv2.VideoCapture(url)
        if not self.cap.isOpened():
            raise RuntimeError(f'cannot open stream: {url}')
        self.sample_fps = sample_fps
        self.name = f'stream {url}'
