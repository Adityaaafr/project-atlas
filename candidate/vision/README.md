# Level 3: Prompt-Driven Object Segmentation & Localization

Give it a plain-English description (`"the red coffee mug near the left edge"`) and a video file, webcam or frame
stream. It finds that object with a VLM, then keeps a **pixel mask** of it on every frame using fast local image
processing, and reports centroid, boxes, orientation, area, velocity and tracking status per frame.

CPU only. No GPU, no deep-learning model on the device; the only "AI" is the external VLM, called asynchronously.

## Quick start (Windows, from the repo root)

```powershell
cd candidate\vision
py -m pip install -r requirements.txt
copy .env.example .env        # then put VISION_API_URL, VISION_API_KEY, VISION_MODEL in .env

# 1. Offline check, no API key (mock grounder, SYNTHETIC sample clip)
py runner.py --prompt "the red box" --video samples\synthetic_red_box.mp4 --grounding-mode mock --save-video

# 2. Video file with the live VLM
py runner.py --prompt "the red coffee mug near the left edge" --video C:\path\to\video.mp4 --save-video

# 3. Webcam (index 0)
py runner.py --prompt "the person holding a backpack" --live 0

# 4. Live frame-by-frame stream from a folder of images (sorted by name)
py runner.py --prompt "the silver wrench" --live C:\path\to\frames\
```

Outputs go to `candidate\vision\out\`: `tracks.jsonl` (always) and `annotated.mp4` (with `--save-video`). Press
`q` in the preview window to stop. The run ends with a summary line: loop FPS, mean/p95 latency and VLM latency.

### All options

| Option | Meaning |
|---|---|
| `--prompt "..."` | Plain-English description of the target (required). |
| `--video FILE` / `--live SRC` | Input: a video file, or a camera index (`0`), a folder of frames, or a stream URL (`rtsp://`, `http://`). |
| `--target-color auto\|none\|COLOUR` | Strict colour gate (see below). `auto` (default) = first colour word in the prompt; `none` = off; or a colour name. |
| `--grounding-mode api\|mock` | `api` (default) uses the VLM from `.env`; `mock` is offline (see below). |
| `--provider auto\|openai\|gemini` | API format. `auto` picks Gemini when the URL is `generativelanguage.googleapis.com`. |
| `--output DIR` | Output folder (default `candidate/vision/out`). |
| `--sample-fps N` | Process at most N frames per second (frames in between are skipped). |
| `--working-width PX` | Processing width (default 640; aspect ratio kept). All pixel outputs are in this resolution. |
| `--save-video` | Write `annotated.mp4`. |
| `--no-display` | No preview window. |
| `--fast` | Video file / folder: process as fast as possible instead of at the recording's own frame rate. |
| `--mock-bbox X1 Y1 X2 Y2` | Mock mode: use this fixed normalized box instead of colour-word search. |
| `--max-frames N` | Stop after N frames. |

## Configuration (environment variables or `candidate/vision/.env`)

| Variable | OpenAI-compatible example | Gemini example |
|---|---|---|
| `VISION_API_URL` | `https://api.openai.com/v1` (base URL or full `.../chat/completions`) | `https://generativelanguage.googleapis.com/v1beta` |
| `VISION_API_KEY` | your key (sent as `Authorization: Bearer`) | your key (sent as `x-goog-api-key`) |
| `VISION_MODEL` | any image-capable model, e.g. `gpt-4o-mini` | e.g. `gemini-2.0-flash` |

OpenAI-compatible also covers OpenRouter, Azure-style proxies, vLLM and LM Studio. Missing or malformed variables
stop the run immediately with a message naming what is missing. `.env` is git-ignored; never commit a key.

**Mock mode** (`--grounding-mode mock`) needs no key. It is a development stand-in, **not** a language model: it
looks for the largest blob of the first colour word in the prompt (red, orange, yellow, green, cyan, blue, purple,
pink, magenta), or uses `--mock-bbox`. It answers in the same background thread with a simulated 0.4 s latency.

## Architecture

```
 frame source ──► process_frame(frame, timestamp, description) ──► result ──► tracks.jsonl
 (sources.py)          (pipeline.py)                                 │        annotated.mp4 / preview
                         │      ▲                                    └──────► (outputs.py, render.py)
       request (non-     │      │ newest result (poll, non-blocking)
       blocking, ≤1      ▼      │
       pending)      VisionGrounder thread ──► adapter.ground() ──► VLM API (OpenAI / Gemini) or Mock
                     (grounder/)                 returns JSON box: a SEED only
                         │
                         ▼ seed box
                 SegmenterTracker (segmenter_tracker/) ──► cleaned binary mask ──► geometry.py
                 GrabCut seed → flow prediction → colour back-projection
                 → clean → component selection → gates → state machine
```

| File | Role |
|---|---|
| `runner.py` | CLI: parses options, opens the source, loops `process_frame`, writes outputs, shows the preview. |
| `pipeline.py` | `VisionPipeline.process_frame()`: the one core API used by every mode, the tests and the benchmark. Decides when to ask the VLM and how to use its answers. |
| `grounder/base.py` | `GroundingResult`, the grounding prompt, JPEG encoding, strict JSON reply parsing. |
| `grounder/adapters.py` | `OpenAICompatibleAdapter`, `GeminiAdapter`, `MockAdapter`; env-var loading and validation. |
| `grounder/worker.py` | `VisionGrounder`: background thread, request queue of one, de-duplication, results tagged with request id / frame time / tracker generation. |
| `segmenter_tracker/tracker.py` | `SegmenterTracker`: seeding, per-frame propagation, plausibility gates, TRACKING / REACQUIRING / LOST. |
| `segmenter_tracker/mask_ops.py` | Morphological cleaning, connected components, GrabCut (box-seeded and mask-refined). |
| `segmenter_tracker/appearance.py` | Colour model: HSV object-vs-background histogram, back-projection, histogram similarity. |
| `geometry.py` | Everything measured from the cleaned mask: centroid, boxes, orientation, area, motion. |
| `sources.py` | `VideoFileSource`, `CameraSource`, `FrameFolderSource`, `StreamSource`: each yields `(frame, timestamp)`. Add a new input by adding one class. |
| `render.py` / `outputs.py` | Overlay drawing / JSONL + MP4 writers and run metrics (monotonic clock). |
| `color_words.py` | Colour words → HSV ranges: the strict colour gate and the mock grounder's colour search. |
| `config.py` | **Every** threshold and tuning number, with units and a comment. |

### How one frame is processed (`process_frame`)

1. Resize to the working width; convert to HSV and gray.
2. **Poll** the grounder for a finished VLM answer (never waits). Use it if it is fresh (see below).
3. **Track locally** (`SegmenterTracker.update`):
   - *Predict*: median Lucas-Kanade optical flow of feature points inside the last mask; if there are too few
     points (or the previous frame had no mask), constant velocity from timestamps.
   - *Search window*: the predicted box, grown by `SEARCH_MARGIN` and by the largest believable jump for the
     elapsed time (`MAX_JUMP_FRAC_PER_S` × frame diagonal × dt).
   - *Segment*: back-project the colour model (P(object | HSV colour), learned from the GrabCut mask against a
     background ring) → threshold → **morphological open** (speckles) **then close** (holes) → connected
     components, dropping small ones. A leak guard keeps the candidate within the predicted mask, dilated.
   - *Select*: pieces lying on the predicted mask are kept together (an occluder can split the object);
     otherwise the plausible component nearest the predicted position wins.
   - *Gate*: reject a candidate that teleports (jump > limit), changes size too fast (area ratio outside
     `AREA_RATIO_MIN..MAX`), or does not look like the target (`1 - Bhattacharyya distance` between its colour
     histogram and the model's < `APPEARANCE_MIN_SIMILARITY`). A rejected candidate is a **miss**: no mask.
   - *Refine*: every `RESEGMENT_INTERVAL_FRAMES` tracked frames, GrabCut re-segments the mask (mask-initialised)
     and the colour model is updated from it (`HIST_LEARN_RATE`).
4. **Maybe ask the VLM** (non-blocking): at start, every `GROUND_INTERVAL_TRACKING_S` while tracking (keyframe),
   when confidence drops below `GROUND_LOW_CONFIDENCE`, and every `GROUND_INTERVAL_SEARCH_S` while
   REACQUIRING / LOST. Only one request is ever pending.
5. **Measure** geometry from the cleaned mask and build the result.

### Strict colour gate (only the colour you asked for)

If the prompt names a colour, only pixels of **that colour** can ever be part of the mask. `color_words.py` turns the
first colour word into HSV pixel ranges (red, orange, yellow, green, cyan, blue, purple, pink, brown, white, black,
gray; synonyms: grey/silver → gray, violet → purple, magenta → pink, teal → cyan). The mask is intersected with
"pixels of that colour" at all four places a mask is made:

1. **Seeding**: GrabCut's cut-out inside the VLM box is gated. If less than `COLOR_SEED_MIN_FRACTION` of it is the
   named colour, the VLM picked an object of another colour and the seed is **rejected**
   (`grounding_event: "VLM box rejected: no green object in it"`).
2. **Every frame**: the colour-model candidate is gated before cleaning.
3. **GrabCut refresh**: the refined mask is gated, so the learned colour model cannot drift to other colours.
4. **LOST search**: the whole-frame search only looks at pixels of the named colour.

`--target-color green` forces a colour; `--target-color none` turns the gate off (for prompts like "the person
holding a backpack", where the colour word does not describe the whole object). The active gate is printed at
start-up, shown in the overlay, and written as `target_color` in every JSONL record. Saturation / brightness limits
are in `config.py` (`COLOR_MIN_SATURATION`, `COLOR_MIN_VALUE`, ...).

### Asynchronous grounding rules

- The frame loop only ever calls `request()` and `poll()`, both instant. The HTTP call runs in the worker thread
  with a timeout (`GROUND_TIMEOUT_S`). A failure (network, HTTP error, bad JSON, timeout) becomes `ok=False`
  and is ignored: no result is invented and the target is never switched because of a failure.
- Each request remembers its frame, timestamp, the tracker **generation** and our box at that moment. A result
  from an older generation (the tracker was re-seeded, lost, or the prompt changed since) is dropped as stale.
- The VLM box is only a **seed**: GrabCut segments the object inside it *on the frame the box was computed
  for*, the colour model is learned from that mask, and the track is propagated to the current frame.
- While TRACKING, a VLM box that overlaps ours (IoU ≥ `GROUND_DISAGREE_IOU`) confirms the track. The tracker
  only re-seeds onto a different object after `GROUND_DISAGREE_COUNT` disagreements in a row, and only if the
  answer is not older than `GROUND_MAX_RESEED_AGE_S`. Answers of "not found" count the same way and lead to LOST.
- Results with confidence below `GROUND_MIN_CONFIDENCE` are treated as "not found", never as a guess.

### Tracking states

```
TRACKING ──miss──► REACQUIRING ──MISSES_TO_LOST misses in a row──► LOST
    ▲                   │  ▲                                          │
    └─CONFIRM_FRAMES ───┘  └── strict colour match (whole frame) ─────┘
      hits in a row,                     or a VLM seed (→ TRACKING directly)
      or the VLM agrees
```

- One noisy frame never causes LOST (it becomes REACQUIRING; `MISSES_TO_LOST = 8`).
- In LOST the old mask, box and centroid are deleted (never reused); `area_px = 0` and every geometry field is
  `null`. Only the colour model is kept, to recognise the object when it comes back.
- In LOST the whole frame is searched for a blob with a *stricter* colour similarity (`LOCAL_REACQ_MIN_SIMILARITY`)
  and a plausible size; it must then be confirmed for `CONFIRM_FRAMES` frames (or by the VLM) before TRACKING.

### Geometry conventions (`geometry.py`)

- Pixel values are in the **working resolution** (`frame_size` in each record); normalized values are 0..1.
- `centroid` = first-order image moments of the mask.
- `bbox` = tight axis-aligned `[x, y, w, h]` of the mask pixels.
- `oriented_bbox` = `cv2.minAreaRect` over all outer contour points: `center`, `size = [length, width]`, `corners`.
- `orientation_deg` = principal axis from second-order central moments (same as PCA of the mask pixels):
  **degrees in [0, 180), counter-clockwise on screen from the +x axis** (0 = horizontal, 90 = vertical).
  `orientation_ambiguous = true` when the axis ratio is below `NEAR_CIRCULAR_RATIO` (round or square shapes).
- `displacement_px` / `velocity_px_s` = centroid change from the previous frame, divided by the real timestamp
  difference; `null` on the first frame after a gap.

## Output: `out/tracks.jsonl`

One JSON object per processed frame, flushed after each line.

| Field | Type | Meaning |
|---|---|---|
| `frame_idx` | int | Index of the processed frame. |
| `timestamp_ms` | float | Stream time (video time, or capture time for cameras). |
| `status` | str | `TRACKING`, `REACQUIRING` or `LOST`. |
| `centroid_px` / `centroid_norm` | [x, y] or null | Mask centroid in px / 0..1. |
| `bbox` | [x, y, w, h] or null | Tight axis-aligned box. |
| `oriented_bbox` | object or null | `center`, `size` ([length, width]), `corners` (4 points). |
| `orientation_deg` | float or null | Principal-axis angle (convention above). |
| `orientation_ambiguous` | bool or null | Near-circular shape: angle not meaningful. |
| `area_px` / `area_pct` | int / float | Mask area in px / % of frame. **0 when no mask.** |
| `displacement_px` / `velocity_px_s` | [dx, dy] or null | Frame-to-frame motion. |
| `confidence` | float | Tracking confidence 0..1 (colour similarity × size stability); 0 without a mask. |
| `fps_instant` | float or null | 1 / time since the previous `process_frame` call (monotonic clock). |
| `latency_ms` | float | Time spent inside `process_frame`. |
| `vlm_sync_age_ms` | float or null | Stream time since the frame of the last VLM answer that confirmed or seeded the track. |
| `target_color` | str or null | Colour enforced by the strict colour gate, or null when it is off. |
| `grounding_event` | str | What happened with a VLM answer on this frame (e.g. `seeded from VLM box`, `VLM agrees`, `stale result ignored`, `error: ...`). |
| `frame_size` | [w, h] | Working resolution the pixel values refer to. |

## Tests and benchmark

```powershell
cd candidate\vision
py -m unittest discover -s tests -v          # 44 tests, ~10 s (also runs under pytest)
py benchmarks\benchmark_fps.py               # writes out\benchmark.json
py benchmarks\benchmark_fps.py --video C:\path\to\clip.mp4 --prompt "the red mug"   # on your own clip
```

All test data is **synthetic**, generated by `tests/synthetic.py` (also used to make `samples/synthetic_red_box.mp4`):
a textured red rotated rectangle on a textured background with a green and a blue distractor. Phases: visible →
moving → partly occluded by a moving bar → absent → back at a new position.

| Test file | What it proves |
|---|---|
| `test_geometry.py` | Rotated rectangle and ellipse with exact ground truth: centroid (±0.5 px), area (±3% / ±2%, pixelization), orientation (±0.5° over 0–170°), tight box, oriented box size, split masks; circle flagged ambiguous; empty / 1-pixel / line masks handled safely. |
| `test_tracking.py` | State machine: TRACKING through motion and occlusion (IoU > 0.9), REACQUIRING on the first missing frame, LOST after exactly `MISSES_TO_LOST`, LOST → REACQUIRING → TRACKING after `CONFIRM_FRAMES`, no mask on any absent frame, stale mask cleared, teleport rejected, same-colour distractor ignored. |
| `test_pipeline.py` | `process_frame` end to end with the mock grounder: status order `… LOST → REACQUIRING → TRACKING`, no mask / `area_px = 0` / null geometry while absent, centroid error < 2 px, velocity ≈ 120 px/s from timestamps, failing API and "not found" never create a mask, stale answers ignored, and a 0.5 s VLM never delays a frame. |
| `test_color_gate.py` | Strict colour gate: with "the green box" no mask pixel is ever non-green and the red target is never touched; with "the red box" the green block is never touched; a VLM box around the red object for a green prompt is rejected (no mask on any frame); a box covering a red and a touching green object keeps only red pixels; colour-word parsing; gate can be turned off. |
| `test_grounder.py` | JSON parsing (fences, 0–1000 boxes, garbage, low confidence), config errors, provider auto-detection, OpenAI request shape and HTTP errors (HTTP mocked), worker de-duplication and exception handling. |

Measured on this machine (11th Gen Intel Core i7-11800H, 16 logical CPUs, CPU only, OpenCV 5.0.0, Python 3.13.8),
640×480, frames fed as fast as possible, simulated 1 s VLM latency in the background thread. **Synthetic input.**

| Case | Frames | Avg FPS | Latency mean | Latency p95 | Max |
|---|---|---|---|---|---|
| Pipeline only, colour gate on (668 TRACKING / 67 REACQUIRING / 165 LOST frames) | 900 | **188** | 5.3 ms | 8.3 ms | 25.4 ms |
| Pipeline + overlay rendering + JSON | 900 | **157** | 5.4 ms | 9.2 ms (loop) | 26.0 ms |
| Stress: target covering 34% of the frame (tracker only) | 300 | ~58 | 17.2 ms | 22.3 ms | 42.0 ms |
| Stress: LOST full-frame search in a cluttered scene (tracker only) | 200 | ~146 | 6.9 ms | 7.3 ms | 9.0 ms |

**15 FPS target: met** in every case, with a wide margin. Real footage will be slower than the synthetic clip (more
texture, larger objects), so `benchmark_fps.py --video` is there to re-measure on any clip. A real webcam run here
was limited by the camera (~22 FPS loop) with ~1.6 ms mean processing time.

## Limitations (honest)

- **The colour gate is strict on purpose.** Parts of the object in another colour (a white logo on a green mug)
  are left out of the mask, and strong coloured lighting or deep shadow can push the object's own pixels outside
  the colour range. Use `--target-color none` when the colour word only describes part of the target.
- **Appearance = colour.** Local tracking relies on the object's colour differing from what surrounds it. A grey
  object on a grey table, or strong lighting changes, will drift or be lost; the periodic VLM check and GrabCut
  refresh limit this but do not remove it.
- **Same-coloured lookalikes**: when LOST, a similar-coloured object of plausible size can be picked up as a
  candidate. It is only reported as REACQUIRING, and the VLM check corrects it, but a few wrong frames are possible.
- **Mask quality** comes from GrabCut seeded by the VLM box. A loose or wrong box gives a loose mask. Thin or
  transparent objects segment poorly.
- **Fast or long occlusions**: if the object moves faster than `MAX_JUMP_FRAC_PER_S` or is hidden for more than
  `MISSES_TO_LOST` frames, it goes LOST and comes back through re-acquisition (a short gap in the output).
- **VLM latency** sets how fast a new target or a correction can appear (one answer per call; only one call is in
  flight). Video files and frame folders are played at their own frame rate by default (like a camera) so the
  answers arrive while the video is playing; `--fast` processes them faster but then answers arrive "late" in
  video time.
- Test and benchmark data are synthetic; no labelled real-world clip was available to measure IoU on real footage.
- The preview window needs `opencv-python` (the headless build has no GUI); without it the run continues and
  `--save-video` still works.
