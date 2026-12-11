"""VisionGrounder: runs a grounding adapter in a background thread so the frame loop never waits for it.

- request(): non-blocking. At most ONE request is in flight and at most one waits (bounded queue of 1);
  a newer request replaces the waiting one, so we never build up a backlog of stale frames.
- poll(): non-blocking. Returns the newest finished result (or None).
- Each request carries the tracker "generation"; the pipeline drops results from an older generation.
"""

import queue
import threading
import time

from grounder.base import GroundingResult


class VisionGrounder:
    def __init__(self, adapter):
        self.adapter = adapter
        self._requests = queue.Queue(maxsize=1)
        self._results = queue.Queue()
        self._next_id = 0
        self._busy = False                      # a request is being processed right now
        self._lock = threading.Lock()
        self.last_request_at = None             # time.monotonic() of the last accepted request
        self.last_latency_s = None
        self._stop = False
        self._thread = threading.Thread(target=self._run, name='vision-grounder', daemon=True)
        self._thread.start()

    @property
    def busy(self):
        with self._lock:
            return self._busy or not self._requests.empty()

    def request(self, frame_bgr, description, frame_timestamp, generation, reason):
        """Queue a grounding request without blocking. Returns the request id, or None if one is already pending."""
        if self.busy:
            return None                          # de-duplicate: only one outstanding request at a time
        with self._lock:
            self._next_id += 1
            req = (self._next_id, frame_bgr.copy(), description, frame_timestamp, generation, reason)
        try:
            self._requests.put_nowait(req)
        except queue.Full:
            return None
        self.last_request_at = time.monotonic()
        return req[0]

    def poll(self):
        """Newest finished result, or None. Older finished results are discarded."""
        latest = None
        while True:
            try:
                latest = self._results.get_nowait()
            except queue.Empty:
                return latest

    def wait_idle(self, timeout_s):
        """Tests/benchmarks only: block until no request is pending (never used inside the frame loop)."""
        end = time.monotonic() + timeout_s
        while self.busy and time.monotonic() < end:
            time.sleep(0.005)

    def close(self):
        self._stop = True

    def _run(self):
        while not self._stop:
            try:
                req_id, frame, description, ts, generation, reason = self._requests.get(timeout=0.1)
            except queue.Empty:
                continue
            with self._lock:
                self._busy = True
            start = time.monotonic()
            try:
                result = self.adapter.ground(frame, description)
            except Exception as exc:  # network errors, timeouts, bad JSON: never crash, never invent a result
                result = GroundingResult(ok=False, error=f'{type(exc).__name__}: {exc}')
            result.request_id, result.frame_timestamp, result.generation = req_id, ts, generation
            result.latency_s = time.monotonic() - start
            result.received_at = time.monotonic()
            self.last_latency_s = result.latency_s
            self._results.put(result)
            with self._lock:
                self._busy = False
