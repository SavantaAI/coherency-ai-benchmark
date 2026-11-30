"""The HTTP client for a closed-choice question, on one of two protocols.

`Client(cfg, key).choose(messages, keys, deadline)` sends one closed
question: the conversation so far and a strict JSON schema whose one field
`choice` must be one of `keys`. It checks the answer itself and checks that
the response says it was served by the pinned model.

- `openai` and `openrouter`: an OpenAI-compatible `/chat/completions`
  endpoint, with temperature 0, the pinned seed and a small `max_tokens`;
  the response must also name the pinned provider.
- `anthropic`: Anthropic's Messages API (`/messages`), with the key in
  `x-api-key` and the pinned `anthropic-version`. The leading system message
  becomes `system`; the model thinks adaptively at the pinned
  `output_config.effort` and the answer is held to the schema by
  `output_config.format`. No temperature or seed is sent: the API refuses
  them for the pinned model, so sampling is the provider's. The answer is
  the one `text` block, read past any thinking blocks, and only when
  `stop_reason` is `end_turn`; a refusal or `max_tokens` is an unusable
  answer. The response names no provider: the provider is the endpoint's
  host. Usage counts thinking (`thinking_tokens`) inside `output_tokens`.
  A 429 or 529 waits for a whole-second `retry-after` when the deadline
  allows it, and `x-should-retry: false` makes any status final.

Failures raise `EndpointError`, a `PolicyError`, for a refused connection,
a timeout, an HTTP error, a
redirect, a response that is not one finished chat completion, an answer
outside the options, a served model or provider other than the pinned one, a
response that arrives after the verdict's deadline. A transport error, a 429
or a 5xx is retried at most once, after a short pause, with the identical
request bytes, and only if the deadline leaves room. Nothing is ever guessed.

Nothing the endpoint sends, and no exception text, reaches an error message
or a record as it came: errors carry an HTTP status and a fixed category,
metadata is recorded only when it matches a conservative pattern, and any
occurrence of the key is replaced by `[key]` (`Client.scrub`). The key is read
from a file (`read_key`) and goes only into the Authorization header of a
request that may not be redirected.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.parse
from typing import Any, Callable, Mapping, Sequence

from cohbench.errors import DeadlineExceeded, EndpointError, PolicyError, Unjudgeable


def thaw(value):
    if isinstance(value, Mapping):
        return {key: thaw(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [thaw(item) for item in value]
    return value


def schema(keys):
    for key in keys:
        if not re.match(r"^[A-Za-z0-9]+$", key):
            raise ValueError(f"option key {key!r} is not alphanumeric")
    return {
        "type": "object",
        "properties": {"choice": {"type": "string", "enum": list(keys)}},
        "required": ["choice"],
        "additionalProperties": False,
    }


KEY_ENV = "COHBENCH_CLASSIFIER_KEY_FILE"
KEY_MARK = "[key]"
WITHHELD = "[withheld]"
SAFE_META = re.compile(r"[A-Za-z0-9_.\-]{1,64}")  # used with fullmatch
FINISHED = "stop"
MESSAGES = "anthropic"  # the protocol name of Anthropic's Messages API
MESSAGES_FINISHED = "end_turn"
THINKING = ("thinking", "redacted_thinking")
CHUNK = 1 << 16


EFFORTS = ("low", "medium", "high", "xhigh", "max")
API_VERSIONS = ("2023-06-01",)
MESSAGES_PROVIDER = "anthropic"


def check_messages_endpoint(e: Mapping[str, Any], where: str, error: type[Exception]) -> None:
    """An endpoint on Anthropic's Messages protocol: the API version and effort
    it sends, no extra body, and the provider name it is recorded under."""
    if e.get("api_version") not in API_VERSIONS:
        raise error(f"{where}.api_version: one of {list(API_VERSIONS)}")
    if e.get("effort") not in EFFORTS:
        raise error(f"{where}.effort: one of {list(EFFORTS)}")
    if "extra_body" in e:
        raise error(f"{where}.extra_body: not sent on the anthropic protocol")
    x = e.get("expect")
    if isinstance(x, Mapping) and x.get("provider") != MESSAGES_PROVIDER:
        raise error(f"{where}.expect.provider: {MESSAGES_PROVIDER!r}, the endpoint's host (the response names no provider)")


class ServedMismatch(EndpointError):
    """The response says another model or provider served it."""


def read_key(path: str | os.PathLike[str] | None = None, *, key_env=KEY_ENV) -> str:
    """The API key from `path`, or from the file named by $COHBENCH_CLASSIFIER_KEY_FILE."""
    p = path or os.environ.get(key_env)
    if not p:
        raise EndpointError(f"no API key file: set {key_env} or pass --key-file")
    try:
        with open(p, "rb") as f:
            raw = f.read()
    except OSError:
        raise EndpointError("the API key file cannot be read") from None
    try:
        key = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise EndpointError("the API key file is not UTF-8 text") from None
    if not key or any(c.isspace() or not c.isprintable() for c in key):
        raise EndpointError("the API key file must hold one key on one line")
    return key


def retryable_status(code: int) -> bool:
    """429 and every 5xx are retried once; every other status is final."""
    return code == 429 or 500 <= code <= 599


def status_category(code: int) -> str:
    if code == 429:
        return "rate limited"
    if code in (401, 403):
        return "not authorised"
    if code == 404:
        return "not found"
    if 400 <= code <= 499:
        return "request refused"
    if 500 <= code <= 599:
        return "server error"
    return "unexpected status"


class _Transient(Exception):
    """A failure worth one retry: its category, fit to show, and on the
    Messages protocol the wait the provider asked for (`retry-after`)."""

    def __init__(self, category: str, retry_after: float | None = None):
        super().__init__(category)
        self.category = category
        self.retry_after = retry_after


class _Final(Exception):
    def __init__(self, category: str):
        super().__init__(category)
        self.category = category


# Where a host has more than one address, an address that failed in transport
# (no answer before the attempt's deadline, a reset, a refused connection) is
# tried after the others for the rest of the process. Measured 2026-11-30: the
# Messages API's IPv6 address went silent for about 30 seconds at a time while
# its IPv4 address answered. HTTP errors move nothing.
def resolve(host, port, family=0, kind=0):
    return socket.getaddrinfo(host, port, family, kind)


_failed_lock = threading.Lock()
_failed: dict[tuple[str, int], list[Any]] = {}


def forget_failed_addresses() -> None:
    with _failed_lock:
        _failed.clear()


def _address_failed(address) -> None:
    if address is None:
        return
    host, port, sockaddr = address
    with _failed_lock:
        order = _failed.setdefault((host, port), [])
        if sockaddr in order:
            order.remove(sockaddr)
        order.append(sockaddr)  # the most recent failure is tried last


def _ordered(host: str, port: int, infos):
    """`infos` with failed addresses last, the least recently failed first."""
    with _failed_lock:
        order = list(_failed.get((host, port), ()))
    return sorted(infos, key=lambda i: order.index(i[4]) if i[4] in order else -1)


class _Attempt:
    def __init__(self):
        self.cancelled = threading.Event()
        self.reserved = threading.Event()
        self.gate = threading.Lock()
        self.ticket = None
        self.sent = False
        self.submitting = False
        self.submission_done = threading.Event()
        self.address = None  # (host, port, sockaddr) the attempt connected to

    def written(self, entry):
        self.ticket = entry["call"]

    def cancel(self):
        with self.gate:
            self.cancelled.set()
            if not self.submitting:
                self.submission_done.set()


class _SendingSocket:
    """Record transmission only after the socket accepts request bytes."""

    def __init__(self, sock, attempt):
        self.sock, self.attempt = sock, attempt

    def __getattr__(self, name):
        return getattr(self.sock, name)

    def sendall(self, data, flags=0):
        remaining = memoryview(data)
        while remaining:
            count = self.sock.send(remaining, flags)
            if not count:
                raise OSError("connection closed during submission")
            self.attempt.sent = True
            remaining = remaining[count:]


class Client:
    def __init__(
        self,
        cfg,
        key: str,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        ledger=None,
    ):
        self._finishes = []
        self._transports = []
        self._previous_served = None
        self.ledger = ledger
        self.cfg = cfg
        self._key = key
        self._messages = cfg.endpoint.get("protocol") == MESSAGES
        u = urllib.parse.urlsplit(
            cfg.endpoint["base_url"].rstrip("/")
            + ("/messages" if self._messages else "/chat/completions")
        )
        self._https = u.scheme == "https"
        self._host = u.hostname or ""
        self._port = u.port or (443 if self._https else 80)
        self._path = u.path + (f"?{u.query}" if u.query else "")
        self.sleep = sleep
        self.clock = clock
        self._lock = threading.RLock()

    def __repr__(self) -> str:  # never shows the key
        return f"Client(model={self.cfg.endpoint['model']!r})"

    def scrub(self, text: str) -> str:
        """`text` with every occurrence of the key replaced by the marker."""
        return text.replace(self._key, KEY_MARK) if self._key else text

    def meta(self, v: Any) -> str | None:
        """A value from the response fit to record or show: short, plain and
        free of the key, or the withheld marker."""
        if v is None:
            return None
        if isinstance(v, str) and SAFE_META.fullmatch(v) and self._key not in v:
            return v
        return WITHHELD

    def session(self) -> threading.RLock:
        """Held for a whole verdict, so one verdict's questions are not interleaved with another's."""
        return self._lock

    def body(
        self, messages: Sequence[Mapping[str, str]], keys: Sequence[str]
    ) -> dict[str, Any]:
        if self._messages:
            return self._messages_body(messages, keys)
        e, s = self.cfg.endpoint, self.cfg.sampling
        b: dict[str, Any] = thaw(e.get("extra_body", {}))
        b.update(
            model=e["model"],
            messages=[dict(m) for m in messages],
            temperature=s["temperature"],
            seed=s["seed"],
            max_tokens=s["max_tokens"],
            stream=False,
            provider=thaw(e["provider"]),
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": self.cfg.schema["name"],
                    "strict": True,
                    "schema": schema(keys),
                },
            },
        )
        if e.get("protocol", "openrouter") == "openai":
            b.pop("provider")
        return b

    def _messages_body(
        self, messages: Sequence[Mapping[str, str]], keys: Sequence[str]
    ) -> dict[str, Any]:
        """Anthropic's Messages request: the leading system message becomes
        `system`; adaptive thinking at the configured effort; the answer held
        to the schema by `output_config.format`. No temperature, seed or
        other sampling field: the provider samples (it refuses them)."""
        e = self.cfg.endpoint
        rest = [dict(m) for m in messages]
        system = rest.pop(0)["content"] if rest and rest[0].get("role") == "system" else None
        if any(m.get("role") not in ("user", "assistant") for m in rest):
            raise EndpointError(
                "only the first message may be a system message on the Messages protocol"
            )
        b: dict[str, Any] = {"model": e["model"], "max_tokens": self.cfg.sampling["max_tokens"]}
        if system is not None:
            b["system"] = system
        b.update(
            messages=rest,
            thinking={"type": "adaptive"},
            output_config={
                "effort": e["effort"],
                "format": {"type": "json_schema", "schema": schema(keys)},
            },
            stream=False,
        )
        return b

    def headers(self) -> dict[str, str]:
        """The request's headers. The key goes only here."""
        if self._messages:
            return {
                "Content-Type": "application/json",
                "x-api-key": self._key,
                "anthropic-version": self.cfg.endpoint["api_version"],
            }
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._key}",
        }

    def _failed(self, status: int, header: Callable[[str], str | None]) -> Exception:
        """The error for a non-200 status: retried (429, 5xx) or final."""
        if 300 <= status <= 399:
            return _Final(
                f"HTTP {status} (redirect refused: an authenticated request is never followed)"
            )
        if not self._messages:
            category = f"HTTP {status} ({status_category(status)})"
            return (
                _Transient(category) if retryable_status(status) else _Final(category)
            )
        # Messages protocol: 529 is the provider's overload; `x-should-retry`
        # and `retry-after` are the provider's advice, read only as plain values.
        what = "overloaded" if status == 529 else status_category(status)
        wait = _retry_after(header("retry-after")) if status in (429, 529) else None
        category = f"HTTP {status} ({what}" + (
            f", retry-after {wait:g} s)" if wait is not None else ")"
        )
        final = (header("x-should-retry") or "").strip().lower() == "false"
        if retryable_status(status) and not final:
            return _Transient(category, wait)
        return _Final(category)

    def flush(self, timeout_s=0.25, *, require_accounting=True):
        """Bounded end-of-episode cleanup; blocked platform calls remain isolated."""
        end = time.monotonic() + timeout_s
        for thread in self._transports + self._finishes:
            thread.join(max(0, end - time.monotonic()))
        self._transports = [t for t in self._transports if t.is_alive()]
        incomplete = sum(
            bool(getattr(t, "accounting_incomplete", False))
            for t in self._finishes
            if not getattr(t, "accounting_reported", False)
        )
        for thread in self._finishes:
            thread.accounting_reported = True
        self._finishes = [t for t in self._finishes if t.is_alive()]
        counts = {
            "blocked_transport_threads": len(self._transports),
            "pending_accounting_threads": len(self._finishes),
            "incomplete_accounting_writes": incomplete,
        }
        if require_accounting and (incomplete or self._finishes):
            raise EndpointError(
                "the call ledger did not complete before its cleanup deadline"
            )
        return counts

    def _record_attempt(self, attempt, usage, outcome, ms):
        if self.ledger is None:
            return

        end = time.monotonic() + 0.25

        def write():
            try:
                if not attempt.reserved.wait(max(0, end - time.monotonic())):
                    raise TimeoutError()
                if attempt.ticket is not None:
                    if not attempt.submission_done.wait(max(0, end - time.monotonic())):
                        raise TimeoutError()
                    if not attempt.sent:
                        self.ledger.not_sent(attempt.ticket, deadline=end)
                    self.ledger.finish(attempt.ticket, usage, outcome, ms, deadline=end)
            except Exception:
                thread.accounting_incomplete = True

        # A blocked filesystem write must not hold process exit. Flush reports it.
        thread = threading.Thread(target=write, daemon=True)
        self._finishes.append(thread)
        thread.start()

    def _post(self, data, cutoff, attempt):
        """Bound reservation and transport by the caller's one absolute cutoff.

        Accounting can wait for a slow reservation flush after the caller leaves.
        The shared gate decides whether a request started before cancellation.
        """
        done, result = threading.Event(), []

        def exchange():
            try:
                try:
                    if self.ledger is not None:
                        self.ledger.start(
                            self.cfg,
                            deadline=cutoff,
                            clock=self.clock,
                            written=attempt.written,
                        )
                finally:
                    attempt.reserved.set()
                result.append((True, self._exchange(data, cutoff, attempt)))
            except (_Final, _Transient, EndpointError) as exc:
                result.append((False, exc))
            except Exception:
                result.append(
                    (False, _Transient("transport error (connection or protocol)"))
                )
            finally:
                attempt.submission_done.set()
                done.set()

        thread = threading.Thread(target=exchange, daemon=True)
        self._transports.append(thread)
        thread.start()
        wall_cutoff = time.monotonic() + max(0, cutoff - self.clock())
        while (
            not done.is_set()
            and self.clock() < cutoff
            and time.monotonic() < wall_cutoff
        ):
            done.wait(
                min(
                    0.05,
                    max(0, cutoff - self.clock()),
                    max(0, wall_cutoff - time.monotonic()),
                )
            )
        completed = done.is_set()
        if not completed or self.clock() >= cutoff:
            _address_failed(attempt.address)
            attempt.cancel()
            if self.ledger is not None and (
                not attempt.reserved.is_set() or attempt.ticket is None
            ):
                raise _Final("attempt not started: ledger unavailable before deadline")
            raise _Transient("transport error (timeout at attempt deadline)")
        ok, value = result[0]
        if not ok:
            raise value
        return value

    def _exchange(self, data: bytes, cutoff: float, attempt) -> bytes:
        """Send and read before the original cutoff, including setup time.

        Platform lookup may finish after abandonment. It cannot proceed to
        request submission after cancellation. A timer closes a held socket.
        """
        fired = attempt.cancelled
        budget = cutoff - self.clock()
        if budget <= 0 or fired.is_set():
            raise _Transient("transport error (timeout at attempt deadline)")
        held: list[socket.socket] = []
        conn: http.client.HTTPConnection | None = None
        resp: http.client.HTTPResponse | None = None

        def cut_off() -> None:
            fired.set()
            for sock in held:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        def late() -> bool:
            return fired.is_set() or self.clock() >= cutoff

        timer = threading.Timer(budget, cut_off)
        timer.daemon = True
        timer.start()
        try:
            try:
                if self._https:
                    conn = http.client.HTTPSConnection(
                        self._host,
                        self._port,
                        timeout=budget,
                        context=ssl.create_default_context(),
                    )
                else:
                    conn = http.client.HTTPConnection(
                        self._host, self._port, timeout=budget
                    )
                if late():
                    raise _Transient("transport error (timeout at attempt deadline)")
                def create_connection(address, timeout=None, source_address=None):
                    host, port = address
                    infos = _ordered(host, port, resolve(host, port, 0, socket.SOCK_STREAM))
                    if not infos:
                        raise OSError("no address")
                    family, kind, proto, _, sockaddr = infos[0]
                    attempt.address = (host, port, sockaddr)
                    sock = socket.socket(family, kind, proto)
                    try:
                        sock.settimeout(timeout)
                        sock.connect(sockaddr)
                    except BaseException:
                        sock.close()
                        raise
                    return sock

                # One address per attempt; a failed one goes last (see `resolve`).
                conn._create_connection = create_connection
                conn.connect()
                if conn.sock is not None:
                    held.append(conn.sock)
                    conn.sock = _SendingSocket(conn.sock, attempt)
                if late():
                    raise _Transient("transport error (timeout at attempt deadline)")
                # Admit submission under the same gate as cancellation.
                # Do not hold the gate during potentially blocking socket I/O.
                with attempt.gate:
                    if late():
                        raise _Transient(
                            "transport error (timeout at attempt deadline)"
                        )
                    attempt.submitting = True
                try:
                    conn.request("POST", self._path, body=data, headers=self.headers())
                finally:
                    attempt.submission_done.set()
                resp = conn.getresponse()
                status = resp.status
                if status != 200:
                    raise self._failed(status, resp.getheader)
                declared = resp.getheader("Content-Length")
                parts: list[bytes] = []
                while True:
                    if late():
                        raise _Transient(
                            "transport error (timeout at attempt deadline)"
                        )
                    piece = resp.read1(CHUNK)
                    if not piece:
                        break
                    parts.append(piece)
                if late():
                    raise _Transient("transport error (timeout at attempt deadline)")
                raw = b"".join(parts)
                # A declared length is read up to and no further; ending short of it is a cut response.
                if declared is not None and (
                    not declared.strip().isdigit() or int(declared) != len(raw)
                ):
                    raise _Transient(
                        "transport error (the body ended before its declared length)"
                    )
                return raw
            except (_Transient, _Final):
                raise
            except (http.client.HTTPException, OSError, ValueError):
                _address_failed(attempt.address)
                if fired.is_set() or self.clock() > cutoff:
                    raise _Transient(
                        "transport error (timeout at attempt deadline)"
                    ) from None
                raise _Transient("transport error (connection or protocol)") from None
        finally:
            timer.cancel()
            for closer in (resp, conn):
                if closer is not None:
                    try:
                        closer.close()
                    except Exception:  # noqa: BLE001 - teardown never replaces the outcome
                        pass

    def _parse(self, raw: bytes) -> Mapping[str, Any]:
        try:
            doc = json.loads(
                raw, object_pairs_hook=_no_duplicates, parse_constant=_no_constant
            )
        except _Duplicate:
            raise EndpointError("the response repeats a field") from None
        except _Constant:
            raise EndpointError(
                "the response holds a non-standard JSON constant (NaN or Infinity)"
            ) from None
        except ValueError:
            raise EndpointError("the response is not JSON") from None
        if not isinstance(doc, Mapping):
            raise EndpointError("the response is not a JSON object")
        return doc

    def choose(
        self,
        messages: Sequence[Mapping[str, str]],
        keys: Sequence[str],
        deadline: float,
    ) -> dict[str, Any]:
        """Decide against the deadline before scheduling the accounting write."""
        data = json.dumps(self.body(messages, keys), ensure_ascii=False).encode("utf-8")
        lim = self.cfg.limits
        attempts = 0
        t0 = self.clock()
        while True:
            if deadline - self.clock() <= 0:
                raise DeadlineExceeded(
                    "the verdict's deadline passed before an answer arrived"
                )
            attempts += 1
            started = self.clock()
            cutoff = min(deadline, started + lim["request_timeout_s"])
            attempt = _Attempt()
            usage = {}
            outcome = "transport_error"
            try:
                raw = self._post(data, cutoff, attempt)
                outcome = "invalid_response"
                doc = self._parse(raw)
                usage = _messages_usage(doc) if self._messages else _usage(doc)
                choice = self._check(doc, keys)
                served = self._served(doc)
                if self.clock() > deadline:
                    outcome = "deadline_exceeded"
                    raise DeadlineExceeded(
                        "the verdict's deadline passed before the answer was accepted"
                    )
                answer = {
                    "choice": choice,
                    "served": served,
                    "usage": usage,
                    "ms": round((self.clock() - t0) * 1000),
                    "attempts": attempts,
                }
                if (
                    self._previous_served is not None
                    and served != self._previous_served
                ):
                    answer["served_change"] = {
                        "before": self._previous_served,
                        "after": served,
                    }
                self._previous_served = served
                outcome = "accepted"
                return answer
            except _Final as exc:
                expired = self.clock() >= deadline
                outcome = "deadline_exceeded" if expired else "rejected"
                error = DeadlineExceeded if expired else EndpointError
                raise error(exc.category) from None
            except _Transient as exc:
                if self.clock() >= deadline:
                    outcome = "deadline_exceeded"
                failure = exc.category
                # Only the Messages protocol reads retry-after; elsewhere it is None.
                wait = max(lim["backoff_s"], exc.retry_after or 0)
            finally:
                self._record_attempt(
                    attempt, usage, outcome, round((self.clock() - started) * 1000)
                )
            if attempts > lim["retries"] or deadline - self.clock() <= wait:
                error = DeadlineExceeded if self.clock() >= deadline else EndpointError
                raise error(
                    f"{failure} after {attempts} attempt{'s' if attempts > 1 else ''}"
                )
            self.sleep(wait)

    def _check(self, doc: Mapping[str, Any], keys: Sequence[str]) -> str:
        if self._messages:
            return self._answer(self._messages_text(doc), keys)
        if "error" in doc:
            raise EndpointError(
                "the endpoint reported an error in a successful response"
            )
        ch = doc.get("choices")
        if not isinstance(ch, list) or len(ch) != 1 or not isinstance(ch[0], Mapping):
            raise EndpointError("the response does not hold exactly one choice")
        fr = ch[0].get("finish_reason")
        if fr != FINISHED:
            raise Unjudgeable(
                f"the answer did not finish normally (finish_reason {self.meta(fr)})"
            )
        msg = ch[0].get("message")
        if not isinstance(msg, Mapping) or msg.get("refusal"):
            raise Unjudgeable(
                "the response holds no answer (missing message or a refusal)"
            )
        content = msg.get("content")
        if not isinstance(content, str):
            raise Unjudgeable("the response holds no answer text")
        return self._answer(content, keys)

    def _messages_text(self, doc: Mapping[str, Any]) -> str:
        """The answer text of a Messages response: its one text block, read
        past any thinking blocks, once the stop reason says the turn ended."""
        if doc.get("type") != "message" or doc.get("role") != "assistant":
            raise EndpointError("the response is not one message")
        stop = doc.get("stop_reason")
        if stop == "refusal":
            details = doc.get("stop_details")
            category = details.get("category") if isinstance(details, Mapping) else None
            raise Unjudgeable(
                f"the model refused to answer (category {self.meta(category)})"
            )
        if stop != MESSAGES_FINISHED:
            raise Unjudgeable(
                f"the answer did not finish normally (stop_reason {self.meta(stop)})"
            )
        blocks = doc.get("content")
        if not isinstance(blocks, list) or not all(
            isinstance(b, Mapping) for b in blocks
        ):
            raise EndpointError("the response content is not a list of blocks")
        texts = [b for b in blocks if b.get("type") == "text"]
        other = [b for b in blocks if b.get("type") not in ("text", *THINKING)]
        if not texts or other:
            raise Unjudgeable("the response holds no answer text")
        if len(texts) != 1 or not isinstance(texts[0].get("text"), str):
            raise Unjudgeable("the response does not hold exactly one text block")
        return texts[0]["text"]

    def _answer(self, content: str, keys: Sequence[str]) -> str:
        try:
            ans = json.loads(
                content, object_pairs_hook=_no_duplicates, parse_constant=_no_constant
            )
        except _Constant:
            raise Unjudgeable(
                "the answer holds a non-standard JSON constant"
            ) from None
        except _Duplicate:
            raise Unjudgeable("the answer repeats a field") from None
        except ValueError:
            raise Unjudgeable("the answer is not JSON") from None
        if (
            not isinstance(ans, Mapping)
            or set(ans) != {"choice"}
            or ans["choice"] not in keys
        ):
            raise Unjudgeable(f"the answer is outside the options {list(keys)}")
        return ans["choice"]

    def _served(self, doc: Mapping[str, Any]) -> dict[str, Any]:
        want = self.cfg.endpoint["expect"]
        model, provider = doc.get("model"), doc.get("provider")
        if model != want["model"]:
            raise ServedMismatch(
                f"served by model {self.meta(model)!r}, the config pins {want['model']!r}"
            )
        if self._messages:
            # The response names no provider: the provider is the endpoint's
            # host, which the config pins. Plain service metadata is kept.
            got = {"model": model, "provider": want["provider"]}
            u = doc.get("usage")
            for field in ("service_tier", "inference_geo"):
                if isinstance(u, Mapping) and u.get(field) is not None:
                    got[field] = self.meta(u[field])
            return got
        if provider != want["provider"]:
            raise ServedMismatch(
                f"served by provider {self.meta(provider)!r}, the config pins {want['provider']!r}"
            )
        got: dict[str, Any] = {"model": model, "provider": provider}
        for field in (
            "system_fingerprint",
            "revision",
            "served_revision",
            "model_revision",
            "weight_revision",
            "weights_revision",
            "deployment_revision",
        ):
            if doc.get(field) is not None:
                got[field] = self.meta(doc[field])
        return got


class _Duplicate(ValueError):
    pass


class _Constant(ValueError):
    pass


def _no_constant(name: str) -> Any:
    raise _Constant(name)


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise _Duplicate()
    return dict(pairs)


def _retry_after(value: str | None) -> float | None:
    """`retry-after` in whole seconds, or None for anything else (a date, text)."""
    if value is None or not re.fullmatch(r"\s*[0-9]{1,5}\s*", value):
        return None
    return float(int(value))


def _messages_usage(doc: Mapping[str, Any]) -> dict[str, int]:
    """Token counts of a Messages response. `output_tokens` is the billed
    output and includes thinking; `thinking_tokens` is its thinking part."""
    u = doc.get("usage")
    if not isinstance(u, Mapping):
        return {}

    def num(v: Any) -> bool:
        return isinstance(v, int) and not isinstance(v, bool) and v >= 0

    fields = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    out = {k: u[k] for k in fields if num(u.get(k))}
    det = u.get("output_tokens_details")
    if isinstance(det, Mapping) and num(det.get("thinking_tokens")):
        out["thinking_tokens"] = det["thinking_tokens"]
    return out


def _usage(doc: Mapping[str, Any]) -> dict[str, int]:
    u = doc.get("usage")
    if not isinstance(u, Mapping):
        return {}

    def num(v: Any) -> bool:
        return isinstance(v, int) and not isinstance(v, bool) and v >= 0

    out = {k: u[k] for k in ("prompt_tokens", "completion_tokens") if num(u.get(k))}
    det = u.get("prompt_tokens_details")
    if isinstance(det, Mapping) and num(det.get("cached_tokens")):
        out["cached_tokens"] = det["cached_tokens"]
    det = u.get("completion_tokens_details")
    if isinstance(det, Mapping) and num(det.get("reasoning_tokens")):
        out["reasoning_tokens"] = det["reasoning_tokens"]
    return out
