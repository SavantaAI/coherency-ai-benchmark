"""A host with two addresses, one of which stops answering: the retry and
every later attempt in the process go to the other address first. This is
the IPv6 blackout measured on 2026-11-30, when the API's IPv6 address lost
packets for about 30 seconds at a time while its IPv4 address answered."""

from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

import pytest

from cohbench import endpoint
from cohbench.errors import EndpointError
from cohbench.user import config as C
from cohbench.user.api import Client

from .anthropic_fake import error, message, replies
from .wire import Recorder

ROOT = Path(__file__).resolve().parents[2]
KEY = "sk-ant-test-0123456789abcdef"
MESSAGES = [{"role": "system", "content": "Closed questions."}, {"role": "user", "content": "Which?"}]


class Silent:
    """Accepts connections and reads the request, then never answers."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.accepted = 0
        self.held = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.accepted += 1
            self.held.append(conn)

    def close(self):
        for c in self.held:
            c.close()
        self.sock.close()


@pytest.fixture(autouse=True)
def fresh_table():
    endpoint.forget_failed_addresses()
    yield
    endpoint.forget_failed_addresses()


@pytest.fixture
def two_addresses(monkeypatch):
    """`api.anthropic.test`-style host whose first address is silent."""
    silent = Silent()
    state = {}

    def resolve(host, port, *args, **kwargs):
        good = state["good"]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", silent.port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", good))]

    monkeypatch.setattr(endpoint, "resolve", resolve)
    yield silent, state
    silent.close()


def client(base_url, sleeps=None):
    doc = json.loads((ROOT / "cohbench/user/configs/anthropic-claude-haiku-5.5.json").read_text())
    doc["endpoint"]["base_url"] = base_url
    doc["limits"].update(request_timeout_s=1.0, backoff_s=0.1)
    return Client(C.parse(doc), KEY, sleep=(sleeps.append if sleeps is not None else (lambda s: None)))


def test_the_retry_goes_to_the_other_address_with_the_same_bytes(two_addresses):
    silent, state = two_addresses
    with Recorder(replies(message("B"))) as good:
        state["good"] = good.port
        c = client(good.base_url)
        got = c.choose(MESSAGES, ["A", "B"], c.clock() + 10)
        assert got["choice"] == "B" and got["attempts"] == 2
        assert silent.accepted == 1 and len(good.requests) == 1


def test_later_attempts_in_the_process_go_to_the_answering_address_first(two_addresses):
    silent, state = two_addresses
    with Recorder(replies(message("B"))) as good:
        state["good"] = good.port
        c = client(good.base_url)
        c.choose(MESSAGES, ["A", "B"], c.clock() + 10)
        # A new client, as each reader input and each classifier config makes one.
        c2 = client(good.base_url)
        got = c2.choose(MESSAGES, ["A", "B"], c2.clock() + 10)
        assert got["attempts"] == 1
        assert silent.accepted == 1 and len(good.requests) == 2


def test_an_http_error_does_not_move_an_address_back(two_addresses, monkeypatch):
    silent, state = two_addresses
    with Recorder(replies((500, {}, error("api_error")), message("A"))) as good:
        state["good"] = good.port

        def resolve(host, port, *args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", good.port)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", silent.port))]

        monkeypatch.setattr(endpoint, "resolve", resolve)
        c = client(good.base_url)
        assert c.choose(MESSAGES, ["A", "B"], c.clock() + 10)["attempts"] == 2
        assert silent.accepted == 0 and len(good.requests) == 2


def test_both_addresses_silent_fails_as_before(two_addresses, monkeypatch):
    silent, _ = two_addresses
    monkeypatch.setattr(endpoint, "resolve", lambda *a, **k: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", silent.port))] * 2)
    c = client(f"http://127.0.0.1:{silent.port}/v1")
    with pytest.raises(EndpointError, match="timeout at attempt deadline"):
        c.choose(MESSAGES, ["A", "B"], c.clock() + 10)
    assert silent.accepted == 2
