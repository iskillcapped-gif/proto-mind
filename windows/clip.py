"""Bounded, local-only Show Me decoder. Runs outside the interactive process."""

from __future__ import annotations

import base64
import io
import json
import stat
import sys
import wave
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from proto_mind.native_show_me import (
    MAX_DURATION_MS,
    MAX_FRAMES,
    MAX_JPEG_BYTES,
    MAX_PACKET_BYTES,
    ShowMe,
)
from windows.storage import atomic_write

MAX_INPUT = 2 * 1024**3
FORMATS = {
    "mov",
    "mp4",
    "matroska",
    "webm",
    "3gp",
    "m4a",
    "avi",
    "asf",
    "ogg",
    "wav",
    "mp3",
    "flac",
    "aac",
    "mpegts",
    "mpeg",
    "aiff",
    "aifc",
    "flv",
    "amr",
    "caf",
    "ac3",
    "opus",
    "au",
    "gif",
}


@contextmanager
def container(file):
    # The demuxer only sees the caller's seekable local file, never a URL.
    import av

    path = Path(file)
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & 0x400
        or not 0 < info.st_size <= MAX_INPUT
    ):
        raise ValueError("Choose a regular media file up to 2 GB.")
    with path.open("rb") as inp:
        with av.open(
            inp, "r", options={"protocol_whitelist": "pipe", "enable_drefs": "0", "use_absolute_path": "0"}
        ) as src:
            if not FORMATS.intersection(src.format.name.split(",")):
                raise ValueError("Choose a self-contained video or audio file.")
            video = next((v for v in src.streams.video if not int(v.disposition) & 1024), None)
            audio = next(iter(src.streams.audio), None)
            if video:
                codec = video.codec_context
                if not 0 < codec.width * codec.height <= 38_000_000:
                    raise ValueError("Video dimensions unavailable or too large.")
                codec.thread_count = 2
            if audio:
                audio.codec_context.thread_count = 1
            durations = [
                round(s.duration * s.time_base * 1000)
                for s in (video, audio)
                if s and s.duration and s.time_base
            ]
            duration = round(src.duration / 1000) if src.duration else max(durations, default=0)
            if duration < 1 or duration > 2**31 - 1 or not (audio or video):
                raise ValueError("No playable interval.")
            fingerprint = [info.st_size, info.st_mtime_ns, info.st_ino]
            yield (
                src,
                video,
                audio,
                dict(duration=duration, audio=bool(audio), video=bool(video), fingerprint=fingerprint),
            )
    after = path.stat()
    if fingerprint != [after.st_size, after.st_mtime_ns, after.st_ino]:
        raise ValueError("The source changed during extraction.")


def encode_frame(frame, limit):
    # Copy out of AV's native buffer before it is recycled.
    from PySide6.QtCore import QBuffer, QIODevice, Qt
    from PySide6.QtGui import QImage, QTransform

    scale = min(1, 1440 / max(frame.width, frame.height))
    rgb = frame.reformat(
        width=max(1, round(frame.width * scale)), height=max(1, round(frame.height * scale)), format="rgb24"
    )
    plane = rgb.planes[0]
    image = QImage(bytes(plane), rgb.width, rgb.height, plane.line_size, QImage.Format_RGB888).copy()
    rotation = getattr(frame, "rotation", 0)
    if rotation:
        image = image.transformed(QTransform().rotate(-rotation))
    for edge in (1440, 1152, 896, 672, 480):
        if max(image.width(), image.height()) > edge:
            image = image.scaled(edge, edge, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        # JFIF density otherwise depends on the monitor or on Qt's headless
        # defaults. A video frame has a pixel size, not a monitor resolution.
        image.setDotsPerMeterX(3780)
        image.setDotsPerMeterY(3780)
        for quality in (83, 70, 53):
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            if not image.save(buf, "JPEG", quality):
                raise ValueError("JPEG unavailable.")
            if buf.size() <= limit:
                return base64.b64encode(buf.data().data()).decode("ascii")
    raise ValueError("Choose a shorter interval.")


def wave_bytes(pcm):
    out = io.BytesIO()
    with wave.open(out, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        stream.writeframes(pcm)
    return out.getvalue()


def selection(file, start, end, with_audio=True, fingerprint=None, *, cover_end=False):
    import av

    if type(start) != int or type(end) != int or start < 0 or not 0 < end - start <= MAX_DURATION_MS:
        raise ValueError("Invalid selection.")
    with container(file) as (src, video, audio, info):
        if end > info["duration"] or fingerprint is not None and info["fingerprint"] != fingerprint:
            raise ValueError("Check the selected source and range.")
        audio = audio if with_audio else None
        if not video and not audio:
            raise ValueError("Select audio for this file.")
        step = 150 if cover_end else 500
        count = min(MAX_FRAMES, max(2 if cover_end else 1, (end - start + step - 1) // step))
        every = ((end - start - 1) / (count - 1) if cover_end else (end - start) / count)
        last = None
        budget = min(240000, MAX_JPEG_BYTES // count)
        frames = []
        offset = src.start_time or 0
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000) if audio else None
        pcm = bytearray((end - start) * 32) if audio else None
        next_sample = 0
        found = False

        def add_audio(chunk):
            nonlocal next_sample, found
            if chunk.pts is not None and chunk.time_base is not None:
                next_sample = round(
                    (float(chunk.pts * chunk.time_base) - (offset / 1_000_000 + start / 1000)) * 16000
                )
            raw = bytes(chunk.planes[0])[: chunk.samples * 2]
            begin = next_sample * 2
            a, b = max(0, begin), min(len(pcm), begin + len(raw))
            if a < b:
                pcm[a:b] = raw[a - begin : b - begin]
                found = True
            next_sample += chunk.samples

        if start >= 1000:
            src.seek(max(0, offset + (start - 500) * 1000), backward=True)
        picked = [s for s in (video, audio) if s]
        done = set()
        next_time = start
        for packet in src.demux(picked):
            if packet.stream.index in done:
                continue
            for frame in packet.decode():
                if frame.pts is None or not frame.time_base:
                    continue
                ms = round(frame.pts * frame.time_base * 1000 - offset / 1000)
                if ms >= end:
                    done.add(packet.stream.index)
                    break
                if isinstance(frame, av.VideoFrame):
                    if cover_end and ms >= start:
                        last = ms, frame
                    if ms < next_time or len(frames) >= count:
                        continue
                    frames.append(dict(ms=ms, jpeg=encode_frame(frame, budget)))
                    next_time = max(ms + 1, round(start + every * len(frames)))
                else:
                    for chunk in resampler.resample(frame):
                        add_audio(chunk)
            if len(done) == len(picked):
                break
        if last and (not frames or last[0] > frames[-1]["ms"]):
            if len(frames) == count:
                frames.pop()
            frames.append(dict(ms=last[0], jpeg=encode_frame(last[1], budget)))
        if audio:
            for chunk in resampler.resample(None):
                add_audio(chunk)
        if not frames and not found:
            raise ValueError("No decodable samples in this interval.")
        result = dict(start=start, end=end, frames=frames)
        if found:
            result["audio"] = base64.b64encode(wave_bytes(pcm)).decode("ascii")
        return result


def packet(state, key, clip, mode="chat", replay=False, *, video=None):
    folder = state / "ShowMePackets"
    folder.mkdir(exist_ok=True)
    if folder.is_symlink() or getattr(folder, "is_junction", lambda: False)():
        raise ValueError("Invalid media folder.")
    data = dict(version=1, conversation=key, mode=mode, replay=replay, **clip)
    if video is not None:
        data["video"] = video
    encoded = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_PACKET_BYTES:
        raise ValueError("Choose a shorter media selection.")
    ref = dict(id=str(uuid4()), sha256=sha256(encoded).hexdigest())
    path = folder / (ref["id"] + ".json")
    atomic_write(path, encoded)
    try:
        ShowMe.read(state, ref, conversation=key, mode=mode, video=video)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return ref


def main():
    try:
        args = json.loads(sys.stdin.buffer.read(65536))
        if args["operation"] == "probe":
            with container(args["file"]) as (_, _, _, info):
                result = info
        elif args["operation"] == "select":
            result = selection(args["file"], args["start"], args["end"], args["audio"], args["fingerprint"],
                               cover_end=args.get("cover_end") is True)
        else:
            raise ValueError()
        sys.stdout.buffer.write(json.dumps(result, separators=(",", ":")).encode("ascii"))
    except Exception:
        # No file paths or native decoder diagnostics are returned to a model.
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
