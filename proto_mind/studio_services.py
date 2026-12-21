"""Provider contracts for Media Studio. Submission and lookup are deliberately separate."""

from __future__ import annotations

import base64
import http.client
import json
import re
import socket
import ssl
import threading
from contextlib import contextmanager
from urllib.parse import quote

from proto_mind.studio_catalog import (
    AVATAR_AUDIO,
    AVATAR_MODEL,
    AVATAR_VOICES,
    AVATARS,
    MAX_AVATAR_WIRE,
    MODELS,
    music_prompt,
)
from proto_mind.studio_login import OAUTH, access

MAX_AUDIO = 48 * 1024 * 1024
MAX_VIDEO = 192 * 1024 * 1024
_HOST = {
    "google": "generativelanguage.googleapis.com",
    "runway": "api.dev.runwayml.com",
    "eleven": "api.elevenlabs.io",
}


class Refused(ValueError):
    """No submission or provider explicitly rejected/failed this attempt."""


class Uncertain(ValueError):
    """A provider may have accepted this attempt. A second POST is never a status check."""


def remote_id(value):
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[\w.-]{1,230}", value, re.ASCII)
        or value in {".", ".."}
    ):
        raise Uncertain("No usable generation ID. Check the provider's library.")
    return value


@contextmanager
def interruptible(stop, disconnect):
    """Stop waiting locally. This is not a promise to cancel a provider-side charge."""
    if stop is None:
        yield
        return
    if stop.is_set():
        raise InterruptedError()
    finished = threading.Event()

    def watch():
        while not finished.wait(0.12):
            if stop.is_set():
                try:
                    disconnect()
                except OSError:
                    pass
                return

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        yield
    finally:
        finished.set()
        watcher.join(0.5)


def _request(route, key, path, body=None, *, audio=False, stop=None):
    headers = {"Accept": "audio/mpeg" if audio else "application/json"}
    if route == "runway":
        headers.update(
            {"Authorization": "Bearer " + key, "X-Runway-Version": "2024-11-06"}
        )
    elif route == "google":
        headers.update({"x-goog-api-key": key, "Api-Revision": "2026-05-20"})
    else:
        headers["xi-api-key"] = key
    payload = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
    bound = (
        MAX_AUDIO
        if audio
        else MAX_VIDEO * 4 // 3 + 2_000_000
        if route == "google"
        else 2_000_000
    )
    conn = http.client.HTTPSConnection(
        _HOST[route],
        timeout=480 if body is not None else 45,
        context=ssl.create_default_context(),
    )
    stream = None

    def detach():
        bound_socket = stream or conn.sock
        if bound_socket is not None:
            bound_socket.shutdown(socket.SHUT_RDWR)

    try:
        with interruptible(stop, detach):
            if stop is not None:
                conn.connect()
                stream = conn.sock
                if stop.is_set():
                    raise InterruptedError()
            conn.request("GET" if body is None else "POST", path, payload, headers)
            with conn.getresponse() as response:
                if not 200 <= response.status <= 299:
                    cls = (
                        Refused
                        if response.status
                        in {400, 401, 402, 403, 404, 413, 415, 422, 429}
                        else Uncertain
                    )
                    raise cls(
                        f"{route} HTTP {response.status}. Check key, quota and model. No retry."
                    )
                if response.length is not None and response.length > bound:
                    raise Uncertain(
                        "Media response too large. Check your provider library."
                    )
                data = response.read(bound + 1)
                if not data or len(data) > bound:
                    raise Uncertain("Missing or oversized media result.")
                if audio:
                    if response.headers.get_content_type() not in {
                        "audio/mpeg",
                        "audio/mp3",
                        "application/octet-stream",
                    }:
                        raise Uncertain(
                            "Expected MP3 audio. Check the provider's library."
                        )
                    return data
                obj = json.loads(data)
                if not isinstance(obj, dict):
                    raise Uncertain("Unexpected media response.")
                return obj
    except (
        http.client.HTTPException,
        OSError,
        UnicodeError,
        json.JSONDecodeError,
        RecursionError,
    ):
        raise Uncertain(
            "Media connection interrupted. Check your provider library. No retry."
        ) from None
    finally:
        conn.close()


def _google(data):
    job = data.get("id")
    result = {"remote": remote_id(job)} if job else {}
    if data.get("status") in ("failed", "cancelled", "incomplete"):
        raise Refused("Google could not complete this generation.")
    if data.get("status") in ("in_progress", "pending", "running", "queued") and job:
        return result
    for step in data.get("steps") or []:
        if step.get("type") != "model_output":
            continue
        for part in step.get("content") or []:
            if part.get("type") not in {"video", "audio"}:
                continue
            if part.get("data"):
                try:
                    return {
                        **result,
                        "bytes": base64.b64decode(part["data"], validate=True),
                    }
                except (ValueError, TypeError):
                    raise Uncertain("Invalid Google media data.") from None
    raise Uncertain(
        "No media in the Google response. Review the generation in AI Studio."
    )


def _runway(data):
    status = data.get("status")
    if status in ("FAILED", "CANCELLED", "CANCELED"):
        raise Refused("The Runway task failed or was cancelled.")
    result = {"remote": remote_id(data.get("id"))}
    if status == "SUCCEEDED":
        output = data.get("output")
        if not isinstance(output, list) or not output or not isinstance(output[0], str):
            raise Uncertain("Runway completed without a video link.")
        result["url"] = output[0]
    return result


def _eleven(data):
    if data.get("status") in ("failed", "cancelled"):
        raise Refused("ElevenLabs could not complete this generation.")
    result = {"remote": remote_id(data.get("id"))}
    if data.get("status") == "completed":
        url = data.get("content_url")
        if not isinstance(url, str) or not url:
            raise Uncertain("ElevenLabs completed without a download.")
        result["url"] = url
    return result


def create(item, ratio, credential, reference=None, *, stop=None):
    """At most one billable operation. Reference is a reverified local (mime, data) pair."""
    model = MODELS[item["model"]]
    route, kind, name = model["route"], model["kind"], model["model"]
    key = access(route, credential)
    if item["model"] == AVATAR_MODEL:
        avatar = item["avatar"]
        face = (
            {"type": "runway-preset", "presetId": avatar}
            if avatar in AVATARS
            else {"type": "custom", "avatarId": avatar}
        )
        if "narration" in item:
            if not reference or reference[0] not in AVATAR_AUDIO.values():
                raise Refused("Choose a local MP3, WAV or M4A.")
            uri = (
                f"data:{reference[0]};base64," + base64.b64encode(reference[1]).decode()
            )
            if len(uri) > MAX_AVATAR_WIRE:
                raise Refused("Choose a shorter recording.")
            speech = {"type": "audio", "audio": uri}
        else:
            if reference is not None:
                raise Refused("Unexpected media for a text avatar.")
            speech = {"type": "text", "text": item["prompt"]}
            if voice := item.get("voice"):
                speech["voice"] = (
                    {"type": "preset", "presetId": voice}
                    if voice in AVATAR_VOICES
                    else {"type": "custom", "id": voice}
                )
        return _runway(
            _request(
                route,
                key,
                "/v1/avatar_videos",
                {"model": name, "avatar": face, "speech": speech},
                stop=stop,
            )
        )
    prompt = music_prompt(item) if kind == "music" else item["prompt"]
    seconds = item["duration"]
    if bool(reference) != bool(item.get("reference")) or (
        reference and not model["reference"]
    ):
        raise Refused("Review the reference image.")
    if route in OAUTH:
        from proto_mind.studio_mcp import invoke

        return invoke(route, key, item, ratio, stop=stop)
    if route == "google":
        params = {"model": name, "input": prompt}
        if kind == "video":
            params["response_format"] = {
                "type": "video",
                "aspect_ratio": ratio,
                "duration": f"{seconds}s",
                "resolution": item["resolution"],
            }
            if reference:
                mime, raw = reference
                params["input"] = [
                    {
                        "type": "image",
                        "mime_type": mime,
                        "data": base64.b64encode(raw).decode(),
                    },
                    {"type": "text", "text": prompt},
                ]
        else:
            prefix = "Instrumental, no vocals. " if item["instrumental"] else ""
            params["input"] = f"Duration: {seconds} seconds. {prefix}{prompt}"
        return _google(_request(route, key, "/v1beta/interactions", params, stop=stop))
    if route == "runway":
        params = {
            "model": name,
            "promptText": prompt,
            "duration": seconds,
            "ratio": "720:1280" if ratio == "9:16" else "1280:720",
        }
        if reference:
            mime, raw = reference
            params["promptImage"] = (
                f"data:{mime};base64," + base64.b64encode(raw).decode()
            )
        path = "/v1/image_to_video" if reference else "/v1/text_to_video"
        return _runway(_request(route, key, path, params, stop=stop))
    if route != "eleven":
        raise Refused("Unknown studio service.")
    if kind == "video":
        return _eleven(
            _request(
                route,
                key,
                "/v1/flows/video",
                {
                    "model_id": name,
                    "prompt": prompt,
                    "duration_secs": seconds,
                    "aspect_ratio": ratio,
                    "resolution": item["resolution"],
                    "generate_audio": True,
                },
                stop=stop,
            )
        )
    if kind == "speech":
        path = "/v1/text-to-speech/" + quote(item["voice"], safe="")
        params = {"text": prompt, "model_id": name}
    elif kind == "music":
        path = "/v1/music"
        params = {
            "prompt": prompt,
            "model_id": name,
            "music_length_ms": seconds * 1000,
            "force_instrumental": item["instrumental"],
        }
    else:
        path = "/v1/sound-generation"
        params = {"text": prompt, "model_id": name, "duration_seconds": seconds}
    return {
        "bytes": _request(
            route,
            key,
            path + "?output_format=mp3_44100_128",
            params,
            audio=True,
            stop=stop,
        )
    }


def lookup(item, credential, remote, *, stop=None):
    """Status only. Never fall back to create()."""
    route = MODELS[item["model"]]["route"]
    key = access(route, credential)
    identifier = remote_id(remote)
    if route in OAUTH:
        from proto_mind.studio_mcp import invoke

        return invoke(route, key, item, None, identifier=identifier, stop=stop)
    if route == "runway":
        return _runway(_request(route, key, "/v1/tasks/" + identifier, stop=stop))
    if route == "eleven" and item["kind"] == "video":
        return _eleven(_request(route, key, "/v1/flows/video/" + identifier, stop=stop))
    if route == "google":
        return _google(
            _request(route, key, "/v1beta/interactions/" + identifier, stop=stop)
        )
    raise Refused("This service has no separate status endpoint.")


def voices(credential):
    data = _request("eleven", access("eleven", credential), "/v2/voices?page_size=100")
    return [
        {"id": row["voice_id"], "name": row["name"][:90]}
        for row in data.get("voices", [])[:100]
        if isinstance(row, dict)
        and isinstance(row.get("name"), str)
        and re.fullmatch("[a-zA-Z0-9_-]{6,80}", str(row.get("voice_id", "")))
    ]
