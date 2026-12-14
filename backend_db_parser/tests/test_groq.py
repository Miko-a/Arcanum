"""Groq client: default model, rate-limit exponential backoff retry, and error messages (requests is mocked)."""

import unittest
from unittest import mock

from kb import groq
from kb.groq import DEFAULT_GROQ_MODEL, GroqClient, GroqError


class _Response:
    def __init__(self, status_code=200, content="ok", text="", headers=None):
        self.status_code = status_code
        self._content = content
        self.text = text
        self.headers = headers or {}

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def rate_limited(seconds):
    return _Response(429, text=f"Rate limit reached in organization org_01abcXYZ. Please try again in {seconds}s.")


class GroqClientTests(unittest.TestCase):
    def setUp(self):
        self.client = GroqClient(api_key="test-key", model="qwen/qwen3.8-27b")
        self.messages = [{"role": "user", "content": "hi"}]

    def test_default_model_is_qwen3_8_27b(self):
        with mock.patch.dict("os.environ", {"GROQ_MODEL": ""}, clear=False):
            client = GroqClient(api_key="test-key")
        self.assertEqual(client.model, DEFAULT_GROQ_MODEL)
        self.assertEqual(DEFAULT_GROQ_MODEL, "qwen/qwen3.8-27b")

    def test_short_rate_limit_is_retried_once(self):
        with mock.patch.object(groq.requests, "post", side_effect=[rate_limited(5.34), _Response(content="jawaban")]) as post, \
             mock.patch.object(groq.time, "sleep") as sleep:
            self.assertEqual(self.client.chat(self.messages), "jawaban")
        sleep.assert_called_once_with(5.34)
        self.assertEqual(post.call_count, 2)

    def test_rate_limit_without_retry_after_uses_exponential_backoff(self):
        responses = [_Response(429), _Response(429), _Response(content="ok")]
        with mock.patch.object(groq.requests, "post", side_effect=responses) as post, \
             mock.patch.object(groq.time, "sleep") as sleep:
            self.assertEqual(self.client.chat(self.messages), "ok")
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1.0, 2.0])
        self.assertEqual(post.call_count, 3)

    def test_long_rate_limit_is_not_waited_for(self):
        with mock.patch.object(groq.requests, "post", return_value=rate_limited(42)) as post, \
             mock.patch.object(groq.time, "sleep") as sleep:
            with self.assertRaises(GroqError) as error:
                self.client.chat(self.messages)
        sleep.assert_not_called()
        self.assertEqual(post.call_count, 1)
        self.assertNotIn("org_", str(error.exception))

    def test_retry_after_header(self):
        responses = [_Response(429, headers={"retry-after": "2"}), _Response(content="ok")]
        with mock.patch.object(groq.requests, "post", side_effect=responses), \
             mock.patch.object(groq.time, "sleep") as sleep:
            self.client.chat(self.messages)
        sleep.assert_called_once_with(2.0)

    def test_errors_hide_the_organization_id(self):
        with mock.patch.object(groq.requests, "post", return_value=_Response(400, text="bad request for org_01abcXYZ")):
            with self.assertRaises(GroqError) as error:
                self.client.chat(self.messages)
        self.assertIn("Groq error 400", str(error.exception))
        self.assertNotIn("01abcXYZ", str(error.exception))

    def test_reasoning_blocks_are_removed_and_empty_answers_fail(self):
        with mock.patch.object(groq.requests, "post", return_value=_Response(content="<think>x</think> Halo")):
            self.assertEqual(self.client.chat(self.messages), "Halo")
        with mock.patch.object(groq.requests, "post", return_value=_Response(content="<think>x</think>")):
            with self.assertRaises(GroqError):
                self.client.chat(self.messages)

    def test_payload_qwen_and_gpt_oss(self):
        with mock.patch.object(groq.requests, "post", return_value=_Response()) as post:
            self.client.chat(self.messages, json_mode=True, max_tokens=100)
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["model"], "qwen/qwen3.8-27b")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["max_tokens"], 100)
        self.assertNotIn("reasoning_effort", body)

        gpt_client = GroqClient(api_key="test-key", model="openai/gpt-oss-120b")
        with mock.patch.object(groq.requests, "post", return_value=_Response()) as post:
            gpt_client.chat(self.messages, json_mode=True, max_tokens=100)
        self.assertEqual(post.call_args.kwargs["json"]["reasoning_effort"], "low")


if __name__ == "__main__":
    unittest.main()
