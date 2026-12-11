"""Shared pieces for every grounding adapter: the result type, the prompt, and JSON parsing."""

import base64
import json
import re
import time
from dataclasses import dataclass, field

import cv2

import config


@dataclass
class GroundingResult:
    """What the VLM said about one frame. bbox_norm is [x1, y1, x2, y2] in 0..1 image coordinates."""
    ok: bool                         # False = the request failed (network, parsing, ...): ignore it
    found: bool = False              # True = the described object is visible in that frame
    bbox_norm: list | None = None
    confidence: float = 0.0
    description: str = ''
    attributes: dict = field(default_factory=dict)
    error: str = ''
    request_id: int = -1
    frame_timestamp: float = 0.0     # timestamp of the frame that was sent (seconds)
    generation: int = 0              # tracker generation when the request was made
    latency_s: float = 0.0           # how long the call took
    received_at: float = 0.0         # time.monotonic() when the result arrived


def build_prompt(description: str) -> str:
    """Instruction sent with every image. Asks for strict JSON so it can be parsed without guessing."""
    return (
        'You are a precise visual grounding system.\n'
        f'Target description: "{description}"\n'
        'Find the ONE object in the image that best matches the whole description, including colour, '
        'position words (left/right/top/bottom/near ...) and relations to other objects. If several '
        'objects look similar, choose the one that matches the position/relation words; do not pick a '
        'similar-looking object that contradicts them. If no object matches, say so: never guess.\n'
        'Reply with ONLY a JSON object, no markdown, in exactly this format:\n'
        '{"found": true or false, "description": "<short description of the chosen object>", '
        '"confidence": <0.0-1.0>, "bbox_norm": [x1, y1, x2, y2], '
        '"attributes": {"color": "...", "position": "..."}, "timestamp": "<ISO time>"}\n'
        'bbox_norm is the tight box around the object, normalized to 0..1 of the image width (x) and '
        'height (y), with (0,0) at the top-left. Use "bbox_norm": null when found is false.'
    )


def encode_jpeg_base64(frame_bgr) -> str:
    """Downscale the frame (longest side <= GROUND_IMAGE_MAX_SIDE) and return base64 JPEG text."""
    h, w = frame_bgr.shape[:2]
    scale = min(1.0, config.GROUND_IMAGE_MAX_SIDE / max(h, w))
    if scale < 1.0:
        frame_bgr = cv2.resize(frame_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode('.jpg', frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, config.GROUND_JPEG_QUALITY])
    if not ok:
        raise ValueError('could not JPEG-encode frame')
    return base64.b64encode(buf.tobytes()).decode('ascii')


def parse_model_reply(text: str) -> GroundingResult:
    """Turn the model's text reply into a GroundingResult. Anything malformed becomes ok=False."""
    match = re.search(r'\{.*\}', text or '', re.DOTALL)  # tolerate ```json fences or extra words
    if not match:
        return GroundingResult(ok=False, error=f'no JSON object in reply: {text[:120]!r}')
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        return GroundingResult(ok=False, error=f'invalid JSON: {exc}')

    found = bool(data.get('found', data.get('bbox_norm') is not None))
    confidence = _to_float(data.get('confidence'), 0.0)
    bbox = normalize_bbox(data.get('bbox_norm')) if found else None
    if found and bbox is None:
        return GroundingResult(ok=False, error=f'found=true but bbox_norm is invalid: {data.get("bbox_norm")!r}')
    if found and confidence < config.GROUND_MIN_CONFIDENCE:
        found, bbox = False, None  # too unsure: treat as not found rather than risk the wrong object
    return GroundingResult(
        ok=True, found=found, bbox_norm=bbox, confidence=confidence,
        description=str(data.get('description', '')), attributes=data.get('attributes') or {},
    )


def normalize_bbox(box):
    """Validate [x1, y1, x2, y2]. Accepts 0..1 or 0..1000 scales (some models use 0..1000). Returns 0..1 or None."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    try:
        x1, y1, x2, y2 = (float(v) for v in box)
    except (TypeError, ValueError):
        return None
    if max(x1, y1, x2, y2) > 1.5:          # looks like a 0..1000 scale
        x1, y1, x2, y2 = (v / 1000.0 for v in (x1, y1, x2, y2))
    x1, x2 = sorted((min(max(x1, 0.0), 1.0), min(max(x2, 0.0), 1.0)))
    y1, y2 = sorted((min(max(y1, 0.0), 1.0), min(max(y2, 0.0), 1.0)))
    if x2 - x1 < 1e-3 or y2 - y1 < 1e-3:
        return None
    return [x1, y1, x2, y2]


def _to_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def now_iso() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%S')
