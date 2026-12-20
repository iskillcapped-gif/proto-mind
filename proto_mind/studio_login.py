"""Native OAuth 2.1 public clients for official creator MCPs. No cookies or shared API keys."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import secrets
import ssl
import subprocess
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

OAUTH = {
    "suno": {
        "resource": "https://api.suno.com/mcp",
        "server": "https://studio-api-prod.suno.com/api/v2/external/oauth/",
        "scope": "api:v0 credits:spend library:read library:write download offline_access",
        "suffix": "/",
    },
    "runway_mcp": {
        "resource": "https://mcp.runwayml.com/mcp",
        "server": "https://mcp.runwayml.com/",
        "scope": "openid api:read_write",
        "suffix": "",
    },
}


def _post(url, fields, *, form=False):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in {
        "mcp.runwayml.com",
        "studio-api-prod.suno.com",
    }:
        raise ValueError("Invalid sign-in host.")
    conn = http.client.HTTPSConnection(
        parts.hostname, timeout=30, context=ssl.create_default_context()
    )
    try:
        body = urlencode(fields).encode() if form else json.dumps(fields).encode()
        mime = "application/x-www-form-urlencoded" if form else "application/json"
        conn.request(
            "POST",
            parts.path,
            body,
            {"Content-Type": mime, "Accept": "application/json"},
        )
        with conn.getresponse() as response:
            if response.status not in (200, 201):
                raise ValueError(
                    f"Sign-in returned HTTP {response.status}. Connect this account again."
                )
            data = json.loads(response.read(65537))
            if not isinstance(data, dict):
                raise ValueError("Invalid sign-in result.")
            return data
    except (http.client.HTTPException, OSError, json.JSONDecodeError, UnicodeError):
        raise ValueError("Sign-in failed. No media generation was requested.") from None
    finally:
        conn.close()


def _part(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 8192
        or any(ord(c) <= 32 or ord(c) > 126 for c in value)
    ):
        raise ValueError("Check the media credential in settings.")
    return value


def _encode(data):
    return base64.urlsafe_b64encode(
        json.dumps(data, separators=(",", ":")).encode()
    ).decode()


def _decode(route, raw):
    try:
        data = json.loads(base64.b64decode(raw, altchars=b"-_", validate=True))
        if data.get("route") != route or type(data["expires"]) is not int:
            raise ValueError
        _part(data["access"])
        _part(data["client"])
        return data
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("Please reconnect this media account.") from None


def _token(route, client, fields, previous=""):
    config = OAUTH[route]
    result = _post(
        config["server"] + "token" + config["suffix"],
        {**fields, "client_id": client, "resource": config["resource"]},
        form=True,
    )
    if str(result.get("token_type", "bearer")).lower() != "bearer":
        raise ValueError("Unsupported media login.")
    expires = int(time.time()) + int(result.get("expires_in") or 3600)
    refresh = result.get("refresh_token") or previous
    return _encode(
        dict(
            route=route,
            client=client,
            access=_part(result.get("access_token")),
            refresh=_part(refresh) if refresh else "",
            expires=expires,
        )
    )


def renewed(route, credential):
    if route not in OAUTH:
        return _part(credential)
    data = _decode(route, credential)
    if data["expires"] > time.time() + 90:
        return credential
    if not data.get("refresh"):
        raise ValueError("Please sign in to this media account again.")
    refresh = _part(data["refresh"])
    return _token(
        route,
        data["client"],
        {"grant_type": "refresh_token", "refresh_token": refresh},
        refresh,
    )


def access(route, credential):
    if route not in OAUTH:
        return _part(credential)
    data = _decode(route, credential)
    if data["expires"] <= time.time() + 5:
        raise ValueError("Session expired. Reconnect in Media settings.")
    return data["access"]


def _launch(url):
    if sys.platform == "darwin":
        return (
            subprocess.run(
                ["/usr/bin/open", url],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
            ).returncode
            == 0
        )
    if os.name == "nt":
        os.startfile(url)
        return True
    return webbrowser.open(url)


class _Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        self.request.settimeout(3)
        super().setup()

    def do_GET(self):
        url = urlsplit(self.path)
        valid = (
            url.path == "/oauth/callback"
            and self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"
        )
        try:
            params = parse_qs(url.query, max_num_fields=24)
            state = params.get("state", [])
            valid = (
                valid
                and len(state) == 1
                and secrets.compare_digest(self.server.nonce, state[0])
            )
        except (ValueError, TypeError):
            valid = False
        if valid:
            code = params.get("code", [])
            self.server.answer = code[0] if len(code) == 1 else ""
        self.send_response(200 if valid else 400)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.end_headers()
        self.wfile.write(
            (
                "Return to Proto-Mind to see your connection status. Можно вернуться в Proto-Mind."
                if valid
                else "Invalid callback."
            ).encode()
        )


def login(route, *, launch=_launch, cancelled=None):
    if route not in OAUTH:
        raise ValueError("Unknown media account.")
    config = OAUTH[route]
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
    )
    with HTTPServer(("127.0.0.1", 0), _Callback) as server:
        server.nonce, server.answer, server.timeout = (
            secrets.token_urlsafe(32),
            None,
            0.5,
        )
        redirect = f"http://127.0.0.1:{server.server_port}/oauth/callback"
        client = _post(
            config["server"] + "register" + config["suffix"],
            {
                "client_name": "Proto-Mind",
                "redirect_uris": [redirect],
                "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "scope": config["scope"],
            },
        )
        identifier = _part(client.get("client_id"))
        url = (
            config["server"]
            + "authorize"
            + config["suffix"]
            + "?"
            + urlencode(
                {
                    "client_id": identifier,
                    "resource": config["resource"],
                    "response_type": "code",
                    "redirect_uri": redirect,
                    "state": server.nonce,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "scope": config["scope"],
                }
            )
        )
        if not launch(url):
            raise ValueError("Open a browser to connect your media account.")
        until = time.monotonic() + 240
        while server.answer is None and time.monotonic() < until:
            if cancelled and cancelled.is_set():
                raise ValueError("Login stopped.")
            server.handle_request()
        if not server.answer:
            raise ValueError("Sign-in was cancelled or timed out.")
        return _token(
            route,
            identifier,
            {
                "grant_type": "authorization_code",
                "redirect_uri": redirect,
                "code_verifier": verifier,
                "code": _part(server.answer),
            },
        )
