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


class Loopback(QObject):
    def __init__(self, owner, dispatch):
        super().__init__(owner)
        self.dispatch = dispatch
        self.server = QTcpServer(self)
        self.server.setMaxPendingConnections(12)
        self.server.newConnection.connect(self.connected)
        self.clients = {}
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
            QTimer.singleShot(8000, c, c.abort)
            if c.bytesAvailable():
                self.handle(c)

    def disconnected(self, c):
        self.clients.pop(c, None)
        c.deleteLater()

    def handle(self, c):
        if self.clients.get(c) is None:
            return
        try:
            self.clients[c] += bytes(c.readAll())
            req = parse(self.clients[c])
            if req is None:
                return
            self.clients[c] = None
            status, item = self.dispatch(*req)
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
