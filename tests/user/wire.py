"""A local server that keeps the exact bytes of every request it receives.

`Recorder(reply)` listens on 127.0.0.1. Each request's raw bytes (request
line, headers and body) are appended to `requests`; `reply(n, head, body)`
returns `(status, extra_headers, body_bytes)` for the n-th request.
`normalised(raw)` replaces the listening port, so a recorded request can be
compared across runs byte for byte.
"""

from __future__ import annotations

import socket
import threading
from typing import Callable

Reply = Callable[[int, bytes, bytes], tuple[int, dict[str, str], bytes]]
REASONS = {200: "OK", 400: "Bad Request", 429: "Too Many Requests", 500: "Internal Server Error", 529: "Overloaded"}


class Recorder:
    def __init__(self, reply: Reply):
        self.reply = reply
        self.requests: list[bytes] = []
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self.port = self._sock.getsockname()[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> "Recorder":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._sock.close()

    def normalised(self, raw: bytes) -> bytes:
        return raw.replace(f"127.0.0.1:{self.port}".encode(), b"127.0.0.1:PORT")

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            with conn:
                buf = b""
                while b"\r\n\r\n" not in buf:
                    piece = conn.recv(65536)
                    if not piece:
                        break
                    buf += piece
                head, _, body = buf.partition(b"\r\n\r\n")
                length = 0
                for line in head.split(b"\r\n")[1:]:
                    name, _, value = line.partition(b":")
                    if name.strip().lower() == b"content-length":
                        length = int(value.strip())
                while len(body) < length:
                    piece = conn.recv(65536)
                    if not piece:
                        break
                    body += piece
                n = len(self.requests)
                self.requests.append(head + b"\r\n\r\n" + body)
                status, headers, out = self.reply(n, head, body)
                lines = [f"HTTP/1.1 {status} {REASONS.get(status, 'Status')}",
                         "Content-Type: application/json", f"Content-Length: {len(out)}", "Connection: close"]
                lines += [f"{k}: {v}" for k, v in headers.items()]
                conn.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + out)
