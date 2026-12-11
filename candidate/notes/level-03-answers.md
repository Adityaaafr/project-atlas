# Level 3 — Engineering Answers

## 1. Hybrid Architecture & Sampling Rate

I split the work into a slow "what is it?" part and a fast "where is it, pixel by pixel?" part. The VLM runs in its own `VisionGrounder` thread with a queue of one. The frame loop only calls `request()` and `poll()`, which return immediately, so `process_frame` never waits for the API. The VLM box is used only as a seed: GrabCut cuts the object out inside it, and from then on each frame is handled locally (optical-flow prediction, colour back-projection, mask cleaning, component selection). The VLM is asked again at start, every 4 s as a keyframe check, when confidence drops, and every 1.5 s while searching. On my i7-11800H (CPU only, 640×480, synthetic sequence, simulated 1 s VLM latency) I measured **206 FPS** with `process_frame` at **4.8 ms mean / 6.5 ms p95**, and 172 FPS including overlay rendering and JSON. My stress cases (a target covering a third of the frame, and a full-frame search while LOST in a cluttered scene) still ran at about 60 and 161 FPS.

## 2. Mask Image Processing

Every candidate mask goes through the same steps:
- **Cleaning:** a morphological open (3 px, removes speckles), then a close (7 px, fills holes); connected components under 60 px are dropped.
- **Selecting the object:** I pick the component that best matches the predicted position, and I keep pieces together when an occluder splits the object.
- **Plausibility gates:** the mask is rejected if it jumps too far for the elapsed time, if its area changes outside 0.35–2.8×, or if its colour histogram does not match the model (Bhattacharyya similarity). These gates are my jitter and noise filter: a bad frame gives no mask instead of a jumpy one.

From the cleaned mask alone I compute:
- **centroid:** from image moments
- **orientation:** from second-order central moments (the same as PCA), 0–180° counter-clockwise from +x, with an "ambiguous" flag for near-round shapes
- **boxes:** the tight axis-aligned box and the `minAreaRect` oriented box
- **area:** in px and as % of the frame
- **motion:** displacement and velocity from real timestamps

I verified this with unit tests on synthetic shapes with exact ground truth (rotated rectangles at 0–170° and an ellipse): centroid within 0.5 px, orientation within 0.5°, area within the 2–3% pixelization error. Empty and 1-pixel masks are handled safely. End to end on the synthetic clip, the centroid error stays under 2 px and the velocity comes out at the true 120 px/s.

## 3. Failure & Re-Acquisition Handling

A frame where no candidate passes the gates is a miss and produces **no mask**. I never carry an old mask forward.
- **TRACKING → REACQUIRING:** the first miss does this, so one noisy frame never causes LOST.
- **REACQUIRING → LOST:** after 8 misses in a row. In LOST the old mask, box and centroid are deleted, and `area_px` is 0 with all geometry `null`. A VLM "not found" answer (confirmed twice while tracking) also leads to LOST.
- **LOST → REACQUIRING:** I keep only the colour model and search the whole frame for a blob with a stricter similarity and a plausible size. Such a blob only counts as REACQUIRING.
- **REACQUIRING → TRACKING:** after 3 consecutive good frames, or when the VLM agrees. A fresh VLM seed goes straight to TRACKING.

VLM answers carry a generation number, so an answer about an older tracking state is ignored. A failed API call is ignored rather than turned into a guess. My tests confirm the exact LOST → REACQUIRING → TRACKING sequence, no mask on any absent frame, and no mask at all when the API fails or says "not found".

## 4. Live API Readiness

The evaluator copies `candidate/vision/.env.example` to `.env` and fills in `VISION_API_URL`, `VISION_API_KEY` and `VISION_MODEL`. Both an OpenAI-compatible endpoint and Gemini REST work; the format is picked from the URL. Then they run one of these:
- `py runner.py --prompt "the red coffee mug near the left edge" --video clip.mp4 --save-video`
- `--live 0` for a webcam
- `--live C:\frames\` for a frame folder

No code edits are needed, and missing variables give a clear error. `--grounding-mode mock` runs everything offline. The hardest edge case is an object whose colour matches its surroundings, or a same-coloured lookalike nearby, because my fast local tracking is colour-based. The VLM keyframe checks correct wrong locks, but a few frames can drift before the next answer arrives. Very thin or transparent objects also segment poorly with GrabCut.
