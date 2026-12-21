"""Bounded offline import, decoding and vertical/landscape editing using PM's packaged PyAV."""

from __future__ import annotations

import math
import sys
from array import array
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path

from proto_mind.native_images import _dimensions

RATE = 44_100
FPS = 24
CAP_VIDEO, CAP_AUDIO = 180, 300
MAX_ASSET = 512 * 1024 * 1024


def _av():
    # This is the same isolated wheel that powers PM Live. Do not depend on PATH / external ffmpeg.
    root = Path(__file__).resolve().parents[1]
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    for packages in (root / "live_packages", root / "dist" / f"live-runtime-{version}"):
        if (packages / "proto-mind-live-runtime.json").is_file() and str(
            packages
        ) not in sys.path:
            sys.path.insert(0, str(packages))
            break
    try:
        import av
    except ImportError:
        raise ValueError(
            "The PM media runtime is missing. Install the complete desktop app."
        ) from None
    return av


def identify(path):
    with path.open("rb") as f:
        head = f.read(48)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", ""
    if head.startswith(b"\xff\xd8"):
        return "jpg", ""
    if head[4:8] in {b"ftyp", b"moov", b"mdat", b"wide"}:
        return "mp4", "mov"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav", "wav"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm", "matroska"
    if (
        head[:3] == b"ID3"
        or head[0:1] == b"\xff"
        and len(head) > 1
        and head[1] & 0xE0 == 0xE0
    ):
        return "mp3", "mp3"
    raise ValueError("Choose MP4, MOV, WebM, MP3, M4A, WAV, PNG or JPEG.")


@contextmanager
def _open(path):
    av = _av()
    _, format = identify(path)
    if not format:
        raise ValueError("Expected playable media.")
    # Supplying a file object plus an explicit demuxer prevents playlist / external file resolution.
    with path.open("rb") as stream:
        with av.open(
            stream,
            mode="r",
            format=format,
            options={"protocol_whitelist": "pipe", "enable_drefs": "0"},
        ) as source:
            yield source


def _duration(stream, source):
    if stream is not None and stream.duration and stream.time_base:
        return float(stream.duration * stream.time_base)
    return (source.duration or 0) / 1_000_000


def _check_frame(width, height):
    if not (0 < width <= 8192 and 0 < height <= 8192 and width * height <= 16_777_216):
        raise ValueError("Video resolution too large.")


def inspect(path):
    size = path.stat().st_size
    if not 0 < size <= MAX_ASSET:
        raise ValueError("Choose a file up to 512 MiB.")
    ext, format = identify(path)
    if not format:
        if size > 4 * 1024 * 1024:
            raise ValueError("Reference pictures must be at most 4 MiB.")
        mime, w, h = _dimensions(path.read_bytes(), "." + ext)
        return {
            "kind": "image",
            "mime": mime,
            "ext": ext,
            "width": w,
            "height": h,
            "duration": 0,
            "size": size,
        }
    with _open(path) as source:
        # Cover art is not a video stream.
        videos = [s for s in source.streams.video if not int(s.disposition) & 0x400]
        video = videos[0] if videos else None
        audio = next(iter(source.streams.audio), None)
        stream = video if video is not None else audio
        if stream is None:
            raise ValueError("No video or audio track found.")
        if video is not None:
            _check_frame(video.width, video.height)
            video.thread_count = 2
        first = next(source.decode(stream), None)
        if first is None:
            raise ValueError("Cannot decode this file.")
        length = _duration(stream, source)
        if not math.isfinite(length) or not 0.005 < length <= 3600:
            raise ValueError("Unknown duration or longer than one hour.")
        row = {
            "kind": "video" if video is not None else "audio",
            "ext": "m4a" if ext == "mp4" and video is None else ext,
            "duration": round(length, 3),
            "size": size,
            "audio": audio is not None,
        }
        if video is not None:
            row.update(width=video.width, height=video.height)
        return row


def _check(cancelled):
    if cancelled and cancelled():
        raise InterruptedError("Local edit stopped.")


def _mix(samples, path, offset, duration, volume, cancelled):
    av = _av()
    with _open(path) as source:
        stream = next(iter(source.streams.audio), None)
        if not stream or volume == 0:
            return
        convert = av.AudioResampler(format="s16", layout="stereo", rate=RATE)
        pos = round(offset * RATE) * 2
        end = min(len(samples), pos + round(duration * RATE) * 2)

        def add(out):
            nonlocal pos
            count = min(end - pos, out.samples * 2)
            values = memoryview(out.planes[0]).cast("h")[:count]
            for i, v in enumerate(values):
                samples[pos + i] += v * volume
            pos += count

        for frame in source.decode(stream):
            _check(cancelled)
            for converted in convert.resample(frame):
                add(converted)
                if pos >= end:
                    return
        for converted in convert.resample(None):
            add(converted)


def _frames(path, count, width, height, cancelled):
    """Resample by presentation timestamps, keeping the full frame and display rotation."""
    av = _av()
    with _open(path) as source:
        stream = next(s for s in source.streams.video if not int(s.disposition) & 0x400)
        stream.thread_count = 2
        graph = start = previous = None
        position = 0
        fallback = float(stream.average_rate or FPS)
        for index, frame in enumerate(source.decode(stream)):
            _check(cancelled)
            _check_frame(frame.width, frame.height)
            if index > 54000:
                raise ValueError("Video frame limit exceeded.")
            timestamp = (
                frame.time if frame.time is not None else index / max(fallback, 1)
            )
            if start is None:
                start = timestamp
            while (
                previous is not None
                and position < count
                and position / FPS < timestamp - start - 0.00001
            ):
                yield previous
                position += 1
            if position == count:
                return
            if graph is None:
                graph = av.filter.Graph()
                filters = [graph.add_buffer(template=frame)]
                angle = round(getattr(frame, "rotation", 0)) % 360
                if angle in (90, 270):
                    filters.append(
                        graph.add("transpose", "cclock" if angle == 90 else "clock")
                    )
                elif angle == 180:
                    filters += [graph.add("hflip"), graph.add("vflip")]
                filters.extend(
                    [
                        graph.add(
                            "scale",
                            f"{width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                        ),
                        graph.add(
                            "pad", f"{width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black"
                        ),
                        graph.add("setsar", "1"),
                        graph.add("format", "pix_fmts=yuv420p"),
                        graph.add("buffersink"),
                    ]
                )
                graph.link_nodes(*filters)
                graph.configure()
            graph.push(frame)
            previous = graph.pull()
        if previous is None or count - position > max(FPS * 2, count // 10):
            raise ValueError("Video ended before its declared duration.")
        while position < count:
            yield previous
            position += 1


def assemble(parts, destination, ratio, *, cancelled=None, progress=None):
    """Parts contain verified paths and technical metadata. Never consume a URL."""
    av = _av()
    videos, sounds = [], []
    duration = 0.0
    for track, path, meta in parts:
        secs = (
            min(meta["duration"], track["duration"] or meta["duration"])
            if track.get("asset")
            else meta["duration"]
        )
        volume = track["level"] / 100
        if track["kind"] == "video":
            count = max(1, round(secs * FPS))
            videos.append((path, count))
            if meta.get("audio") and volume:
                sounds.append((path, duration, secs, volume))
            duration += count / FPS
        else:
            sounds.append((path, track["offset"], secs, volume))
    if not videos:
        duration = max((t + n for _, t, n, _ in sounds), default=0)
    if not 0 < duration <= (CAP_VIDEO + 0.5 if videos else CAP_AUDIO + 0.5):
        raise ValueError("Local mix supports 3 min of video or 5 min of audio.")
    if not videos and not any(v for *_, v in sounds):
        raise ValueError("All tracks are muted.")
    samples = array("f", [0.0]) * (round(duration * RATE) * 2) if sounds else array("f")
    for path, offset, secs, volume in sounds:
        if offset >= duration:
            raise ValueError("A soundtrack starts after the video ends.")
        _mix(samples, path, offset, secs, volume, cancelled)
    width, height = (720, 1280) if ratio == "9:16" else (1280, 720)
    total = sum(n for _, n in videos)
    with av.open(
        str(destination), mode="w", format="mp4", options={"movflags": "+faststart"}
    ) as out:
        video = audio = None
        if videos:
            codec = "libx264" if "libx264" in av.codecs_available else "mpeg4"
            video = out.add_stream(codec, rate=FPS)
            video.width, video.height, video.pix_fmt = width, height, "yuv420p"
            video.codec_context.thread_count = 2
            if codec == "libx264":
                video.options = {"preset": "veryfast", "crf": "19"}
            else:
                video.bit_rate = 5_000_000
        if samples:
            audio = out.add_stream("aac", rate=RATE)
            audio.layout = "stereo"
            audio.bit_rate = 160_000
        audio_pos = 0

        def encode_audio(target):
            nonlocal audio_pos
            while audio_pos < min(len(samples) // 2, target):
                _check(cancelled)
                n = min(1024, len(samples) // 2 - audio_pos)
                data = array(
                    "h",
                    (
                        int(max(-32768, min(32767, v)))
                        for v in samples[audio_pos * 2 : (audio_pos + n) * 2]
                    ),
                )
                frame = av.AudioFrame(format="s16", layout="stereo", samples=n)
                frame.sample_rate, frame.pts, frame.time_base = (
                    RATE,
                    audio_pos,
                    Fraction(1, RATE),
                )
                frame.planes[0].update(data.tobytes())
                out.mux(audio.encode(frame))
                audio_pos += n

        index = 0
        for path, count in videos:
            for frame in _frames(path, count, width, height, cancelled):
                _check(cancelled)
                frame.pts, frame.time_base, frame.pict_type = index, Fraction(1, FPS), 0
                out.mux(video.encode(frame))
                index += 1
                encode_audio(round(index * RATE / FPS))
                if progress and index % FPS == 0:
                    progress(index, total)
        if video:
            out.mux(video.encode())
        if audio:
            encode_audio(len(samples) // 2)
            out.mux(audio.encode())
    info = inspect(destination)
    if (
        info["kind"] != ("video" if videos else "audio")
        or abs(info["duration"] - duration) > 0.25
    ):
        raise ValueError("The local export did not pass verification.")
    return info


def thumbnail(path, meta):
    """A small, in-memory poster or first 20 seconds of peaks for the local editor."""
    if meta["kind"] == "audio":
        return _peaks(path)
    import base64

    av = _av()
    _check_frame(meta["width"], meta["height"])
    if meta["kind"] == "image":
        codec = av.CodecContext.create("png" if meta["ext"] == "png" else "mjpeg", "r")
        planes = codec.decode(av.Packet(path.read_bytes()))
        frame = planes[0]
    else:
        with _open(path) as source:
            stream = next(
                s for s in source.streams.video if not int(s.disposition) & 0x400
            )
            stream.thread_count = 1
            frame = next(source.decode(stream))
    _check_frame(frame.width, frame.height)
    scale = min(1, 400 / max(frame.width, frame.height))
    encoder = av.CodecContext.create("mjpeg", "w")
    encoder.width = max(2, int(frame.width * scale / 2) * 2)
    encoder.height = max(2, int(frame.height * scale / 2) * 2)
    encoder.pix_fmt = "yuvj420p"
    encoder.time_base = Fraction(1, 25)
    picture = frame.reformat(
        width=encoder.width, height=encoder.height, format=encoder.pix_fmt
    )
    picture.pts = 0
    data = b"".join(bytes(packet) for packet in encoder.encode(picture))
    if not 0 < len(data) <= 128 * 1024:
        raise ValueError("Preview is unavailable.")
    return {
        "poster": "data:image/jpeg;base64," + base64.b64encode(data).decode(),
        "rotation": round(getattr(frame, "rotation", 0)) % 360,
    }


def _peaks(path):
    av = _av()
    with _open(path) as source:
        stream = next(iter(source.streams.audio))
        convert = av.AudioResampler(format="s16", layout="mono", rate=8000)
        count = min(20 * 8000, max(1, round(_duration(stream, source) * 8000)))
        peaks = [0] * 96
        pos = 0
        for frame in source.decode(stream):
            for chunk in convert.resample(frame):
                samples = memoryview(chunk.planes[0]).cast("h")[
                    : min(chunk.samples, count - pos)
                ]
                for sample in samples:
                    i = pos * len(peaks) // count
                    peaks[i] = max(peaks[i], abs(sample))
                    pos += 1
            if pos >= count:
                break
    high = max(1, max(peaks))
    return {"peaks": [round(value * 100 / high) for value in peaks]}
