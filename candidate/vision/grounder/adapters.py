"""Grounding adapters. Each one answers: where is `description` in this frame? -> GroundingResult.

- OpenAICompatibleAdapter: any /chat/completions endpoint that accepts image_url content (OpenAI, Azure-style
  proxies, OpenRouter, vLLM, LM Studio, ...).
- GeminiAdapter: Google Gemini REST generateContent.
- MockAdapter: offline. Uses a fixed box if given, otherwise finds a blob of the colour named in the
  description. It is a development stand-in, not a real language model.
"""

import os
import time

import cv2
import numpy as np
import requests

import config
from color_words import color_mask, find_color
from grounder.base import GroundingResult, build_prompt, encode_jpeg_base64, parse_model_reply, normalize_bbox


class ConfigError(Exception):
    """Raised when API mode is selected but the environment variables are missing or invalid."""


def load_api_settings():
    """Read and validate VISION_API_URL / VISION_API_KEY / VISION_MODEL from the environment (.env loaded by runner)."""
    url = os.environ.get('VISION_API_URL', '').strip()
    key = os.environ.get('VISION_API_KEY', '').strip()
    model = os.environ.get('VISION_MODEL', '').strip()
    missing = [name for name, value in (('VISION_API_URL', url), ('VISION_API_KEY', key), ('VISION_MODEL', model)) if not value]
    if missing:
        raise ConfigError(
            f'API grounding needs these environment variables: {", ".join(missing)}. '
            'Set them in candidate/vision/.env (see .env.example) or run with --grounding-mode mock.')
    if not url.startswith(('http://', 'https://')):
        raise ConfigError(f'VISION_API_URL must start with http:// or https:// (got {url!r}).')
    return url, key, model


def make_adapter(mode: str, provider: str = 'auto', mock_bbox=None):
    """Build the adapter for --grounding-mode {api,mock}. provider: auto | openai | gemini."""
    if mode == 'mock':
        return MockAdapter(fixed_bbox=mock_bbox)
    url, key, model = load_api_settings()
    if provider == 'auto':
        provider = 'gemini' if 'generativelanguage.googleapis.com' in url else 'openai'
    if provider == 'gemini':
        return GeminiAdapter(url, key, model)
    if provider == 'openai':
        return OpenAICompatibleAdapter(url, key, model)
    raise ConfigError(f'unknown provider {provider!r} (use auto, openai or gemini)')


class OpenAICompatibleAdapter:
    name = 'openai-compatible'

    def __init__(self, url, key, model):
        # Accept either the full .../chat/completions URL or a base URL such as https://api.openai.com/v1
        self.url = url if url.rstrip('/').endswith('/chat/completions') else url.rstrip('/') + '/chat/completions'
        self.key, self.model = key, model

    def ground(self, frame_bgr, description) -> GroundingResult:
        body = {
            'model': self.model,
            'temperature': 0,
            'messages': [{
                'role': 'user',
                'content': [
                    {'type': 'text', 'text': build_prompt(description)},
                    {'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + encode_jpeg_base64(frame_bgr)}},
                ],
            }],
        }
        resp = requests.post(self.url, json=body, timeout=config.GROUND_TIMEOUT_S,
                             headers={'Authorization': f'Bearer {self.key}'})
        if resp.status_code != 200:
            return GroundingResult(ok=False, error=f'HTTP {resp.status_code}: {resp.text[:200]}')
        try:
            text = resp.json()['choices'][0]['message']['content']
        except (KeyError, IndexError, ValueError) as exc:
            return GroundingResult(ok=False, error=f'unexpected response shape: {exc}')
        if isinstance(text, list):  # some servers return content parts
            text = ''.join(part.get('text', '') for part in text if isinstance(part, dict))
        return parse_model_reply(text)


class GeminiAdapter:
    name = 'gemini'

    def __init__(self, url, key, model):
        # VISION_API_URL may be the base (https://generativelanguage.googleapis.com/v1beta) or a full :generateContent URL
        if ':generateContent' in url:
            self.url = url
        else:
            self.url = f'{url.rstrip("/")}/models/{model}:generateContent'
        self.key, self.model = key, model

    def ground(self, frame_bgr, description) -> GroundingResult:
        body = {
            'contents': [{'parts': [
                {'text': build_prompt(description)},
                {'inline_data': {'mime_type': 'image/jpeg', 'data': encode_jpeg_base64(frame_bgr)}},
            ]}],
            'generationConfig': {'temperature': 0, 'responseMimeType': 'application/json'},
        }
        resp = requests.post(self.url, json=body, timeout=config.GROUND_TIMEOUT_S,
                             headers={'x-goog-api-key': self.key})
        if resp.status_code != 200:
            return GroundingResult(ok=False, error=f'HTTP {resp.status_code}: {resp.text[:200]}')
        try:
            parts = resp.json()['candidates'][0]['content']['parts']
            text = ''.join(p.get('text', '') for p in parts)
        except (KeyError, IndexError, ValueError) as exc:
            return GroundingResult(ok=False, error=f'unexpected response shape: {exc}')
        return parse_model_reply(text)


class MockAdapter:
    """Offline stand-in for a VLM (development and tests only)."""
    name = 'mock'

    def __init__(self, fixed_bbox=None, latency_s=config.MOCK_LATENCY_S):
        self.fixed_bbox = normalize_bbox(fixed_bbox) if fixed_bbox else None
        self.latency_s = latency_s

    def ground(self, frame_bgr, description) -> GroundingResult:
        time.sleep(self.latency_s)  # runs in the grounding worker thread: simulates a slow API, never the frame loop
        if self.fixed_bbox:
            return GroundingResult(ok=True, found=True, bbox_norm=self.fixed_bbox, confidence=0.9,
                                   description=f'mock fixed box for "{description}"')
        color = find_color(description)
        if color is None:
            return GroundingResult(ok=True, found=False, confidence=0.0,
                                   description='mock: no colour word in the description, cannot ground offline')
        hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
        mask = color_mask(hsv, color)
        n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        h, w = mask.shape
        if n <= 1 or stats[1:, cv2.CC_STAT_AREA].max() < config.MOCK_MIN_AREA_FRAC * h * w:
            return GroundingResult(ok=True, found=False, confidence=0.0, description=f'mock: no {color} object')
        best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        x, y, bw, bh = stats[best, :4]
        return GroundingResult(ok=True, found=True, bbox_norm=[x / w, y / h, (x + bw) / w, (y + bh) / h],
                               confidence=0.8, description=f'mock: largest {color} blob',
                               attributes={'color': color})
