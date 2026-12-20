"""Bounded one-request loopback transport for the PM Remote v1 companion."""

from __future__ import annotations

import re
import time
from http import HTTPStatus

from PySide6.QtCore import QObject, QTimer
from PySide6.QtNetwork import QHostAddress, QTcpServer

from windows.storage import encode

HEAD = 16_384
BODY = 96 * 1024


class Refused(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def parse(raw):
    if len(raw) > HEAD + BODY + 4:
        raise Refused(413, "request_too_large")
    boundary = raw.find(b"\r\n\r\n")
    if boundary > HEAD or (boundary < 0 and len(raw) > HEAD):
        raise Refused(413, "headers_too_large")
    if boundary < 0:
        return None
    lines = raw[:boundary].decode("utf-8").split("\r\n")
    method, url, version = lines[0].split(" ")
    if (
        version != "HTTP/1.1"
        or method not in ("GET", "POST")
        or not re.fullmatch(r"/v1/[A-Za-z0-9/-]+(?:\?[a-z]+=[A-Za-z0-9-]+)?", url)
    ):
        raise ValueError("request")
    headers = {}
    for line in lines[1:]:
        name, value = line.split(":", 1)
        name = name.lower()
        if not re.fullmatch(r"[a-z0-9-]+", name) or name in headers or re.search(r"[\0-\x1f\x7f]", value):
            raise ValueError("header")
        headers[name] = value.strip()
    if not headers.get("host") or headers.keys() & {
        "transfer-encoding",
        "origin",
        "expect",
        "upgrade",
        "content-encoding",
        "sec-fetch-site",
    }:
        raise ValueError("headers")
    size = headers.get("content-length", "0")
    if not re.fullmatch(r"[0-9]{1,6}", size) or int(size) > BODY:
        raise ValueError("length")
    n = int(size)
    if (method == "GET" and n) or (
        method == "POST"
        and (n == 0 or headers.get("content-type", "").lower().split(";")[0] != "application/json")
    ):
        raise ValueError("type")
    body = raw[boundary + 4 :]
    if len(body) > n:
        raise ValueError("body")
    if len(body) < n:
        return None
    return method, url, headers.get("authorization", ""), body


class DuckFeed:
    """A read-only, already authenticated stream, never a command endpoint."""

    def __init__(self, sample, release):
        self.sample = sample
        self.release = release
        self.last = None
        self.written = 0.0
        self.timer = None

    def close(self):
        if self.timer:
            self.timer.stop()
        self.release()


class Loopback(QObject):
    def __init__(self, owner, dispatch):
        super().__init__(owner)
        self.dispatch = dispatch
        self.server = QTcpServer(self)
        self.server.setMaxPendingConnections(12)
        self.server.newConnection.connect(self.connected)
        self.clients = {}
        self.streams = {}
        self.budget = 60
        self.tick = time.monotonic()

    def start(self, port=8765):
        if self.server.isListening():
            return
        if not self.server.listen(QHostAddress("127.0.0.1"), port):
            raise OSError(self.server.errorString())

    def close(self):
        self.server.close()
        for client in list(self.clients):
            self.end_stream(client)
            client.abort()
        self.clients.clear()

    def connected(self):
        while self.server.hasPendingConnections():
            c = self.server.nextPendingConnection()
            if not c:
                break
            now = time.monotonic()
            self.budget = min(60, self.budget + (now - self.tick) * 12)
            self.tick = now
            if len(self.clients) >= 12 or not c.peerAddress().isLoopback() or self.budget < 1:
                c.abort()
                c.deleteLater()
                continue
            self.budget -= 1
            self.clients[c] = b""
            c.setReadBufferSize(HEAD + BODY + 5)
            c.disconnected.connect(lambda c=c: self.disconnected(c))
            c.readyRead.connect(lambda c=c: self.handle(c))
            QTimer.singleShot(8000, c, lambda c=c: self.timeout(c))
            if c.bytesAvailable():
                self.handle(c)

    def timeout(self, c):
        if c in self.clients and c not in self.streams:
            c.abort()

    def end_stream(self, c):
        stream = self.streams.pop(c, None)
        if stream is not None:
            stream.close()

    def disconnected(self, c):
        self.end_stream(c)
        self.clients.pop(c, None)
        c.deleteLater()

    def stream(self, c, feed):
        self.clients[c] = None
        self.streams[c] = feed
        c.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                b"Transfer-Encoding: chunked\r\nConnection: close\r\n"
                b"Cache-Control: no-store, no-transform\r\nX-Accel-Buffering: no\r\n"
                b"X-Content-Type-Options: nosniff\r\n\r\n")
        feed.timer = QTimer(c, interval=42)
        feed.timer.timeout.connect(lambda: self.frame(c))
        feed.timer.start()
        self.frame(c)

    def frame(self, c):
        feed = self.streams.get(c)
        if not feed:
            return
        try:
            now = time.monotonic()
            row = feed.sample()
            if row is not None and c.bytesToWrite() < 4096:
                if feed.last == row and now - feed.written < 0.83:
                    return
                wire = b"data: " + encode(row).encode() + b"\n\n"
                if len(wire) <= 510:
                    chunk = f"{len(wire):x}\r\n".encode() + wire + b"\r\n"
                    if c.write(chunk) == len(chunk):
                        feed.last = row
                        feed.written = now
                        return
            elif row is not None and now - feed.written < 5:
                return
        except Exception:
            pass  # No token, animation state or socket content belongs in a log.
        self.end_stream(c)
        c.abort()

    def handle(self, c):
        if c in self.streams:
            self.end_stream(c)
            c.abort()
            return
        if self.clients.get(c) is None:
            return
        try:
            self.clients[c] += bytes(c.readAll())
            req = parse(self.clients[c])
            if req is None:
                return
            self.clients[c] = None
            status, item = self.dispatch(*req)
            if isinstance(item, DuckFeed) and status == 200:
                self.stream(c, item)
                return
            payload = encode(item).encode()
        except Refused as ex:
            status, payload = ex.status, encode(dict(error=ex.code)).encode()
        except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
            status, payload = 400, b'{"error":"bad_request"}'
        except Exception:
            status, payload = 503, b'{"error":"connection_unavailable"}'
        self.clients[c] = None
        c.write(
            (
                f"HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\nContent-Type: application/json\r\n"
                f"Cache-Control: no-store\r\nConnection: close\r\nContent-Length: {len(payload)}\r\n\r\n"
            ).encode()
            + payload
        )
        c.disconnectFromHost()
