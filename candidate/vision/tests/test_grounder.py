"""Grounder tests: reply parsing, configuration errors, worker de-duplication and failure handling (offline)."""

import os
import sys
import time
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from grounder import ConfigError, GroundingResult, VisionGrounder, make_adapter  # noqa: E402
from grounder.adapters import GeminiAdapter, OpenAICompatibleAdapter  # noqa: E402
from grounder.base import build_prompt, parse_model_reply  # noqa: E402


class ParseReplyTest(unittest.TestCase):
    def test_plain_json(self):
        r = parse_model_reply('{"found": true, "confidence": 0.9, "bbox_norm": [0.1, 0.2, 0.3, 0.4], '
                              '"description": "red mug", "attributes": {"color": "red"}}')
        self.assertTrue(r.ok and r.found)
        self.assertEqual(r.bbox_norm, [0.1, 0.2, 0.3, 0.4])

    def test_markdown_fence_and_1000_scale(self):
        r = parse_model_reply('Sure!\n```json\n{"found": true, "confidence": 0.8, "bbox_norm": [100, 200, 300, 400]}\n```')
        self.assertTrue(r.ok and r.found)
        self.assertEqual(r.bbox_norm, [0.1, 0.2, 0.3, 0.4])

    def test_not_found_and_low_confidence(self):
        self.assertFalse(parse_model_reply('{"found": false, "bbox_norm": null, "confidence": 0.0}').found)
        r = parse_model_reply('{"found": true, "confidence": 0.1, "bbox_norm": [0.1, 0.1, 0.2, 0.2]}')
        self.assertTrue(r.ok)
        self.assertFalse(r.found)                         # too unsure -> not found, never a guess

    def test_garbage_is_a_failure_not_a_result(self):
        for text in ('no idea', '{"found": true, "bbox_norm": [1, 2]}', '{"found": true, "bbox_norm": [0.5, 0.5, 0.5, 0.5]}', ''):
            r = parse_model_reply(text)
            self.assertFalse(r.ok, text)

    def test_prompt_mentions_description_and_json(self):
        p = build_prompt('the red coffee mug near the left edge')
        self.assertIn('the red coffee mug near the left edge', p)
        self.assertIn('bbox_norm', p)


class ConfigTest(unittest.TestCase):
    def test_missing_variables(self):
        with mock.patch.dict(os.environ, {'VISION_API_URL': '', 'VISION_API_KEY': '', 'VISION_MODEL': ''}):
            with self.assertRaises(ConfigError) as ctx:
                make_adapter('api')
            self.assertIn('VISION_API_KEY', str(ctx.exception))

    def test_bad_url(self):
        with mock.patch.dict(os.environ, {'VISION_API_URL': 'api.example.com', 'VISION_API_KEY': 'k', 'VISION_MODEL': 'm'}):
            with self.assertRaises(ConfigError):
                make_adapter('api')

    def test_provider_auto_detection(self):
        env = {'VISION_API_KEY': 'k', 'VISION_MODEL': 'gemini-2.0-flash',
               'VISION_API_URL': 'https://generativelanguage.googleapis.com/v1beta'}
        with mock.patch.dict(os.environ, env):
            a = make_adapter('api')
            self.assertIsInstance(a, GeminiAdapter)
            self.assertTrue(a.url.endswith('/models/gemini-2.0-flash:generateContent'))
        env.update({'VISION_API_URL': 'https://api.openai.com/v1', 'VISION_MODEL': 'gpt-4o-mini'})
        with mock.patch.dict(os.environ, env):
            a = make_adapter('api')
            self.assertIsInstance(a, OpenAICompatibleAdapter)
            self.assertEqual(a.url, 'https://api.openai.com/v1/chat/completions')

    def test_openai_request_and_reply_shape(self):
        """The adapter sends the image + prompt and parses choices[0].message.content (HTTP mocked)."""
        a = OpenAICompatibleAdapter('https://example.test/v1', 'k', 'm')
        reply = mock.Mock(status_code=200)
        reply.json.return_value = {'choices': [{'message': {'content': '{"found": true, "confidence": 0.9, "bbox_norm": [0.1,0.1,0.5,0.5]}'}}]}
        with mock.patch('requests.post', return_value=reply) as post:
            r = a.ground(np.zeros((48, 64, 3), np.uint8), 'the cup')
        body = post.call_args.kwargs['json']
        self.assertEqual(body['messages'][0]['content'][1]['type'], 'image_url')
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'], 'Bearer k')
        self.assertTrue(r.ok and r.found)

    def test_http_error_is_a_failure(self):
        a = GeminiAdapter('https://example.test/v1beta', 'k', 'gemini')
        with mock.patch('requests.post', return_value=mock.Mock(status_code=429, text='rate limited')):
            r = a.ground(np.zeros((48, 64, 3), np.uint8), 'the cup')
        self.assertFalse(r.ok)
        self.assertIn('429', r.error)


class SlowAdapter:
    name = 'slow'

    def __init__(self):
        self.calls = 0

    def ground(self, frame, description):
        self.calls += 1
        time.sleep(0.2)
        return GroundingResult(ok=True, found=False)


class WorkerTest(unittest.TestCase):
    def test_request_is_non_blocking_and_deduplicated(self):
        adapter = SlowAdapter()
        g = VisionGrounder(adapter)
        frame = np.zeros((48, 64, 3), np.uint8)
        start = time.monotonic()
        first = g.request(frame, 'x', 0.0, 1, 'start')
        second = g.request(frame, 'x', 0.1, 1, 'keyframe')      # one already pending -> refused
        self.assertLess(time.monotonic() - start, 0.05)          # request() returns immediately
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertIsNone(g.poll())                              # not finished yet
        g.wait_idle(2.0)
        r = g.poll()
        self.assertEqual(r.request_id, first)
        self.assertEqual(r.generation, 1)
        self.assertEqual(adapter.calls, 1)
        g.close()

    def test_exception_becomes_failed_result(self):
        class Boom:
            name = 'boom'

            def ground(self, frame, description):
                raise ConnectionError('network down')
        g = VisionGrounder(Boom())
        g.request(np.zeros((8, 8, 3), np.uint8), 'x', 0.0, 1, 'start')
        g.wait_idle(2.0)
        r = g.poll()
        self.assertFalse(r.ok)
        self.assertIn('network down', r.error)
        g.close()


if __name__ == '__main__':
    unittest.main()
