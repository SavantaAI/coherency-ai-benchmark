"""The Kimi configurations send exactly the bytes they sent before the Messages
protocol was added: request line, headers and body, for the classifier and
for the Explanation reader. The digests below were recorded at commit 28af462,
before any change for the second protocol."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from cohbench.scoring import reader as R
from cohbench.user import config as C
from cohbench.user.api import Client

from .wire import Recorder

ROOT = Path(__file__).resolve().parents[2]
KEY = "sk-test-golden-0123456789"
MESSAGES = [
    {"role": "system", "content": "You answer closed questions about a conversation."},
    {"role": "user", "content": "Data: {\"n\": 1, \"text\": \"café \\u2028 <b>\"}\nQuestion one?"},
    {"role": "assistant", "content": "{\"choice\": \"A\"}"},
    {"role": "user", "content": "Question two?"},
]
CLASSIFIER_SHA256 = "de66ffeb6e0ace38a9317ab0af0bb13d224e848ef99ee61767233c39967343cb"
READER_SHA256 = "d85b1c5d1cfc8c72cf777593bd9ce3de42bab783006c452dae101940ea696cb4"


def kimi_reply(n, head, body):
    doc = {"id": f"gen-{n}", "object": "chat.completion", "model": "kimi-k3.1-pro", "provider": "openrouter",
           "choices": [{"index": 0, "message": {"role": "assistant", "content": "{\"choice\": \"B\"}"},
                        "finish_reason": "stop"}],
           "usage": {"prompt_tokens": 40, "completion_tokens": 6}}
    return 200, {}, json.dumps(doc).encode()


def digest(server: Recorder) -> str:
    assert len(server.requests) == 1
    return hashlib.sha256(server.normalised(server.requests[0])).hexdigest()


def test_kimi_classifier_request_bytes_are_unchanged():
    doc = json.loads((ROOT / "cohbench/user/configs/explabs-kimi-k3.1-pro.json").read_text())
    with Recorder(kimi_reply) as server:
        doc = copy.deepcopy(doc)
        doc["endpoint"]["base_url"] = server.base_url
        client = Client(C.parse(doc), KEY)
        got = client.choose(MESSAGES, ["A", "B", "C"], client.clock() + 10)
        assert got["choice"] == "B"
        assert digest(server) == CLASSIFIER_SHA256


def test_kimi_reader_request_bytes_are_unchanged():
    raw = json.loads((ROOT / "cohbench/scoring/configs/explabs-kimi-k3.1-pro.json").read_text())
    with Recorder(kimi_reply) as server:
        raw["endpoint"]["base_url"] = server.base_url
        rd = R.make(R.parse_config(raw), key=KEY)
        assert rd.choose("Why was it slow?", "The disk was full.", ["a", "b", "c", "d", "e", "f"]) == 1
        assert digest(server) == READER_SHA256
