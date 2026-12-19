"""Offline full duplex WebRTC loopback. No microphone, desktop capture, OpenAI key or API traffic."""
import asyncio
import base64
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import struct
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
PEER = ROOT / "proto_mind/live_rtc.py"
PACKAGES = ROOT / "dist" / f"live-runtime-{sys.version_info.major}.{sys.version_info.minor}"
sys.path[:0] = [str(PACKAGES), str(ROOT)]

import av
from aiortc import RTCPeerConnection, RTCConfiguration, RTCSessionDescription
from proto_mind.live_rtc import Microphone, Screen, BLOCK, SILENCE, RATE


def image(y):
    codec = av.CodecContext.create("mjpeg", "w")
    codec.width, codec.height, codec.pix_fmt = 320, 180, "yuvj420p"
    codec.time_base = Fraction(1, 5)
    frame = av.VideoFrame(320, 180, "yuvj420p")
    for p, color in zip(frame.planes, (y, 128, 128)):
        p.update(bytes([color]) * p.buffer_size)
    packet, = codec.encode(frame)
    return base64.b64encode(bytes(packet)).decode("ascii")


def signal():
    return b"".join(struct.pack("<h", round(math.sin(i * math.pi / 24) * 5000)) for i in range(BLOCK // 2))


async def answer_fixture():
    """The Swift and Qt clients exchange only synthetic SDP with this subprocess.

    Echo decoded *dimensions*, never pixels. This exercises the native pipes,
    media tracks and control channel without starting a billable session.
    """
    sdp = json.loads(sys.stdin.buffer.readline(70_000))["sdp"]
    remote = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    finished = asyncio.Event()
    tasks = []
    audio = Microphone()
    channel = None
    counts = {"mic": 0, "images": 0, "visible": 0, "hidden": 0}

    def send(kind, **data):
        if channel and channel.readyState == "open":
            channel.send(json.dumps(dict(type=kind, **data)))

    @remote.on("datachannel")
    def open_channel(peer):
        nonlocal channel
        assert peer.label == "oai-events"
        channel = peer

        @peer.on("message")
        def message(raw):
            event = json.loads(raw)
            if event["type"] == "session.close":
                send("session.closed", usage=counts)
                finished.set()
            elif event["type"] == "session.instructions.append":
                if event["content"].startswith("The user started"):
                    counts["visible"] += 1
                if event["content"].startswith("Live view is OFF"):
                    counts["hidden"] += 1
                send("session.instructions.appended", client_event_id=event["event_id"])

        send("session.started", session={"id": "fixture-only"})

    async def receive(track):
        from aiortc.mediastreams import MediaStreamError
        try:
            while not finished.is_set():
                frame = await track.recv()
                if track.kind == "video":
                    counts["images"] += 1
                    send("session.output_transcript.delta", delta=f"{frame.width}x{frame.height}")
                else:
                    if max(memoryview(frame.planes[0]).cast("h")) > 300:
                        counts["mic"] += 1
                    audio.append(signal())
        except MediaStreamError:
            pass

    @remote.on("track")
    def got_track(track):
        tasks.append(asyncio.create_task(receive(track)))

    try:
        async with asyncio.timeout(25):
            await remote.setRemoteDescription(RTCSessionDescription(sdp, "offer"))
            remote.addTrack(audio)
            await remote.setLocalDescription(await remote.createAnswer())
            answer = {"session": {"id": "fixture-only"}, "transport": {
                "type": "webrtc", "sdp": remote.localDescription.sdp}}
            print(json.dumps(answer), flush=True)
            await finished.wait()
            await asyncio.sleep(0.2)
    finally:
        for task in tasks:
            task.cancel()
        await remote.close()
        await asyncio.gather(*tasks, return_exceptions=True)


class LiveRTCChecks(unittest.IsolatedAsyncioTestCase):
    async def test_no_replay_after_mute_or_detach(self):
        mic = Microphone()
        mic.append(signal())
        mic.mute(True)
        mic.append(signal())
        mic.mute(False)
        self.assertEqual(bytes((await mic.recv()).planes[0]), SILENCE)
        screen = Screen("a")
        screen.push(base64.b64decode(image(64)))
        screen.stop()
        self.assertIsNone(screen.latest)
        self.assertIsNone(screen.push(base64.b64decode(image(220))))
        self.assertIsNone(screen.latest)

    async def test_same_peer_two_shares_and_audio_survives(self):
        async with asyncio.timeout(20):
            await self.loopback()

    async def loopback(self):
        remote = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-B", "-u", str(PEER), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            limit=2_300_000, cwd=ROOT, env={k: v for k, v in os.environ.items()
                                          if k in ("PATH", "SystemRoot", "SYSTEMROOT", "TMPDIR")})
        result, events, tracks, speech = [], [], {}, []
        connected = asyncio.Event()
        audio = Microphone()
        jobs = []

        async def read():
            while line := await proc.stdout.readline():
                result.append(json.loads(line))
                if result[-1].get("op") == "audio":
                    block = base64.b64decode(result[-1]["data"])
                    self.assertEqual(len(block), BLOCK)
                    speech.append(max(struct.unpack("<480h", block)))

        async def send(op, **values):
            proc.stdin.write((json.dumps(dict(op=op, **values)) + "\n").encode())
            await proc.stdin.drain()

        async def wait_for(ok):
            async with asyncio.timeout(5):
                while not ok():
                    if proc.returncode is not None:
                        raise AssertionError("peer closed early")
                    await asyncio.sleep(0.02)

        @remote.on("datachannel")
        def datachannel(channel):
            self.assertEqual(channel.label, "oai-events")

            @channel.on("message")
            def message(raw):
                packet = json.loads(raw)
                events.append(packet)
                if packet["type"] == "session.close":
                    channel.send(json.dumps({"type": "session.closed", "usage": {"test": True}}))

            channel.send(json.dumps({"type": "session.started", "session": {"id": "test"}}))
            channel.send(json.dumps({"type": "session.input_transcript.delta", "delta": "sample"}))
            connected.set()

        async def collect(track):
            from aiortc.mediastreams import MediaStreamError
            try:
                while True:
                    frame = await track.recv()
                    if track.kind == "video":
                        self.assertEqual((frame.width, frame.height), (320, 180))
                        tracks["video"].append(bytes(frame.planes[0])[0])
                    else:
                        tracks["audio"].append(max(memoryview(frame.planes[0]).cast("h")))
            except MediaStreamError:
                return

        @remote.on("track")
        def track(t):
            tracks[t.kind] = []
            jobs.append(asyncio.create_task(collect(t)))

        async def talk():
            pcm = signal()
            while True:
                audio.append(pcm)
                await send("mic", data=base64.b64encode(pcm).decode("ascii"))
                await asyncio.sleep(0.02)

        try:
            offer = json.loads(await proc.stdout.readline())
            self.assertEqual(offer["op"], "offer")
            self.assertIn("m=audio ", offer["sdp"])
            self.assertIn("m=video ", offer["sdp"])
            self.assertIn("H264/90000", offer["sdp"])
            self.assertNotIn("VP8/90000", offer["sdp"])
            await remote.setRemoteDescription(RTCSessionDescription(sdp=offer["sdp"], type="offer"))
            remote.addTrack(audio)
            await remote.setLocalDescription(await remote.createAnswer())
            jobs.append(asyncio.create_task(read()))
            await send("answer", sdp=remote.localDescription.sdp)
            await connected.wait()
            await wait_for(lambda: any(i.get("event", {}).get("delta") == "sample" for i in result))
            self.assertIn({"op": "video", "available": True}, result)
            await asyncio.sleep(0.3)
            self.assertEqual(speech, [], "An idle Opus track must not leave the speaker active")
            conversation = asyncio.create_task(talk())
            jobs.append(conversation)
            await wait_for(lambda: max(tracks["audio"], default=0) > 500 and max(speech, default=0) > 500)
            await send("signal", event={"type": "session.commentary.append", "content": "ok"})
            await send("frame", id="unapproved", data=image(145))
            self.assertFalse(tracks["video"])
            for index, (token, shade) in enumerate((("first", 52), ("second", 208)), 1):
                prior = len(tracks["video"])
                await send("start", id=token)
                jpeg = image(shade)
                for _ in range(8):
                    await send("frame", id=token, data=jpeg)
                    await asyncio.sleep(0.09)
                await wait_for(lambda: len(tracks["video"]) > prior and abs(tracks["video"][-1] - shade) < 22)
                self.assertIn({"op": "sharing", "id": token}, result)
                await send("stop")
                await wait_for(lambda: sum("OFF" in i.get("content", "") for i in events) == index)
                await asyncio.sleep(0.16)
                last, heard = len(tracks["video"]), len(tracks["audio"])
                for _ in range(6):
                    await send("frame", id=token, data=jpeg)
                    await asyncio.sleep(0.06)
                self.assertEqual(len(tracks["video"]), last)
                self.assertGreater(len(tracks["audio"]), heard + 3)
            self.assertEqual(events[0]["type"], "session.commentary.append")
            await send("mute", value=True)
            await asyncio.sleep(0.64)
            self.assertLess(max(tracks["audio"][-5:]), 250)
            await send("mute", value=False)
            await wait_for(lambda: max(tracks["audio"][-2:]) > 500)
            conversation.cancel()
            await asyncio.sleep(0.8)
            settled = len(speech)
            await asyncio.sleep(0.22)
            self.assertEqual(len(speech), settled)
            await send("signal", event={"type": "session.close"})
            self.assertEqual(await proc.wait(), 0)
            self.assertEqual(result[-1]["event"]["type"], "session.closed")
            self.assertEqual((await proc.stderr.read()), b"")
            print("Opus both ways, two H.264 shares in one call, no frames after stops, mute and final usage OK")
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            for task in jobs:
                task.cancel()
            await remote.close()
            for err in await asyncio.gather(*jobs, return_exceptions=True):
                if isinstance(err, Exception):
                    raise err


if __name__ == "__main__":
    if sys.argv[1:] == ["--answer"]:
        asyncio.run(answer_fixture())
    else:
        unittest.main()
