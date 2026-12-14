import unittest
from unittest import mock

import requests

from kb import embedding
from kb.embedding import EmbeddingError, OllamaEmbedder, format_query, to_pgvector


class _Response:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


class EmbeddingHelperTests(unittest.TestCase):
    def test_query_uses_qwen3_instruction_format(self):
        text = format_query("  build raiden untuk pemula ")
        self.assertTrue(text.startswith("Instruct: Given a question about a Genshin Impact character build"))
        self.assertTrue(text.endswith("\nQuery:build raiden untuk pemula"))

    def test_pgvector_literal(self):
        self.assertEqual(to_pgvector([0.5, -1, 2.25]), "[0.5,-1.0,2.25]")


class OllamaEmbedderTests(unittest.TestCase):
    def setUp(self):
        self.embedder = OllamaEmbedder(url="http://ollama.test/", model="qwen3-embedding:0.6b")

    def test_documents_are_sent_without_instruction(self):
        with mock.patch.object(embedding.requests, "post", return_value=_Response(payload={"embeddings": [[0.1, 0.2]]})) as post:
            vectors = self.embedder.embed_documents(["  Character: Raiden Shogun  "])
        self.assertEqual(vectors, [[0.1, 0.2]])
        url = post.call_args.args[0]
        body = post.call_args.kwargs["json"]
        self.assertEqual(url, "http://ollama.test/api/embed")
        self.assertEqual(body["input"], ["Character: Raiden Shogun"])
        self.assertEqual(body["model"], "qwen3-embedding:0.6b")
        self.assertFalse(body["truncate"])

    def test_query_is_sent_with_instruction(self):
        with mock.patch.object(embedding.requests, "post", return_value=_Response(payload={"embeddings": [[1.0]]})) as post:
            self.assertEqual(self.embedder.embed_query("raiden"), [1.0])
        self.assertEqual(post.call_args.kwargs["json"]["input"], [format_query("raiden")])

    def test_empty_input_makes_no_request(self):
        with mock.patch.object(embedding.requests, "post") as post:
            self.assertEqual(self.embedder.embed_documents([]), [])
        post.assert_not_called()

    def test_connection_error_is_wrapped(self):
        with mock.patch.object(embedding.requests, "post", side_effect=requests.ConnectionError("down")):
            with self.assertRaises(EmbeddingError):
                self.embedder.embed_documents(["x"])

    def test_http_error_is_wrapped(self):
        with mock.patch.object(embedding.requests, "post", return_value=_Response(404, text="model not found")):
            with self.assertRaisesRegex(EmbeddingError, "404"):
                self.embedder.embed_documents(["x"])

    def test_count_mismatch_is_rejected(self):
        with mock.patch.object(embedding.requests, "post", return_value=_Response(payload={"embeddings": [[0.1]]})):
            with self.assertRaises(EmbeddingError):
                self.embedder.embed_documents(["a", "b"])

    def test_mixed_dimensions_are_rejected(self):
        with mock.patch.object(embedding.requests, "post", return_value=_Response(payload={"embeddings": [[0.1], [0.1, 0.2]]})):
            with self.assertRaises(EmbeddingError):
                self.embedder.embed_documents(["a", "b"])


if __name__ == "__main__":
    unittest.main()
