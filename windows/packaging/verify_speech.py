"""Windows acceptance test using synthesized speech. No microphone or API calls."""

import json
import os
import struct
import subprocess
import sys
import time
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from windows.bridge import ROOT
from windows.language_packs import PACKS, install

SAMPLE = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$speech=New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
  $voice=$speech.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'en-*' } | Select-Object -First 1
  if (-not $voice) { exit 2 }
  $speech.SelectVoice($voice.VoiceInfo.Name)
  $format=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,16,1)
  $speech.SetOutputToWaveFile($env:PM_SPEECH_TEST,$format)
  $speech.Speak('Hello, please show me the list of my projects.')
  $speech.SetOutputToNull()
  $speech.SetOutputToWaveFile(($env:PM_SPEECH_TEST+'.stop.wav'),$format)
  $speech.Speak('Stop.')
  $speech.SetOutputToNull()
  $speech.SetOutputToWaveFile(($env:PM_SPEECH_TEST+'.change.wav'),$format)
  $speech.Speak('Please change the project name.')
} finally { $speech.Dispose() }
"""


def interrupt(folder, pack, sample):
    """Real Qt pipe, Vosk and voice state. Acoustic playback and the mic are replaced by fixtures."""
    from PySide6.QtCore import QEventLoop, QObject
    from PySide6.QtWidgets import QApplication

    from windows.local_voice import Echo, LocalVoice
    from windows.storage import Model, Profile, Store
    from windows.tasks import Tasks

    app = QApplication([])
    profile = Profile(folder)
    profile.prepare()
    host = QObject()
    store = host.store = Store(profile)
    store.set("voice.policy", "manual")
    key = store.create(model=Model("mock"))
    host.tasks = Tasks(store, host)
    call = LocalVoice(host, key, host, "en", pack)
    failed, flushed, events = [], [], []
    call.mic.start = lambda: None
    call.failed.connect(failed.append)
    call.asr.flushed.connect(lambda: flushed.append(True))
    call.asr.spoken.connect(lambda text, final: events.append((text, final)))

    def pump(condition):
        start = time.monotonic()
        while True:
            app.processEvents(QEventLoop.AllEvents, 25)
            assert not failed, failed
            if condition():
                return
            if time.monotonic() - start > 24:
                raise TimeoutError("Voice acceptance test")
            time.sleep(0.005)

    def play(name):
        flushed.clear()
        events.clear()
        call.discard()
        call.echo = Echo("Hello, please show me the list of my projects.")
        call.set_state("speaking")
        call.speaker.busy = True
        suffix = ("." + name + ".wav") if name else ""
        with wave.open(str(sample) + suffix, "rb") as source:
            while frame := source.readframes(1600):
                call.level(0.4)
                call.capture(frame)
                pump(lambda: call.asr.child.bytesToWrite() < 24000)
        call.asr.feed(b"")
        pump(lambda: flushed)
        print(
            "Voice interruption",
            name or "echo",
            "ASR",
            events,
            "phase",
            call.state,
            "speaker busy",
            call.speaker.busy,
            "draft",
            call.transcript,
            flush=True,
        )
        assert not store.messages(key) and not host.tasks.busy

    try:
        call.start()
        pump(lambda: call.state == "listening")
        play("")
        assert call.speaker.busy and call.state == "speaking"
        play("stop")
        assert not call.speaker.busy and call.state == "listening" and not call.transcript
        play("change")
        assert not call.speaker.busy and call.state == "listening" and "project" in call.transcript
    finally:
        call.close()
        host.tasks.close()
        store.close()


def verify():
    with TemporaryDirectory(prefix="PM проверка ") as temp:
        folder = Path(temp).resolve()
        pack = install(folder, PACKS["en"])
        assert pack.available(folder)
        file = folder / "Пример.wav"
        # SAPI occasionally stalls in the default STA on a fresh Windows VM.
        # Retry only the disposable offline fixture, never the app or its assertions.
        for attempt in range(2):
            try:
                result = subprocess.run(
                    [
                        str(Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
                        "-NoProfile", "-NonInteractive", "-MTA", "-Command", SAMPLE,
                    ],
                    check=False,
                    env={**os.environ, "PM_SPEECH_TEST": str(file)},
                    timeout=45,
                )
                break
            except subprocess.TimeoutExpired:
                if attempt:
                    raise
                print("SAPI fixture timed out. Regenerating once in a fresh process.", flush=True)
                for wav in folder.glob("Пример.wav*"):
                    wav.unlink()
        if result.returncode == 2:
            print("No installed English SAPI voice. Checking the local recognizer on silence only.")
            pcm = bytes(48000)
        else:
            result.check_returncode()
            with wave.open(str(file), "rb") as sound:
                assert (sound.getnchannels(), sound.getsampwidth(), sound.getframerate()) == (1, 2, 16000)
                pcm = sound.readframes(sound.getnframes())
        frame = bytearray()
        for i in range(0, len(pcm), 3200):
            data = pcm[i : i + 3200]
            frame.extend(struct.pack("<Ii", 1, len(data)) + data)
        frame.extend(struct.pack("<Ii", 1, 0))
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-B",
                "-s",
                "-u",
                "-m",
                "windows.speech_worker",
                str(pack.folder(folder)),
            ],
            input=frame,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            check=True,
            timeout=40,
        )
        words = [json.loads(line) for line in result.stdout.splitlines()]
        assert words[0]["ready"] and words[-1]["flushed"]
        text = " ".join(x["text"] for x in words[1:] if x["final"]).strip()
        if file.is_file():
            print("Local Windows synthesized sample recognized:", text)
            assert {"hello", "show", "list", "projects", "project"}.intersection(text.split()), text
            interrupt(folder, pack, file)
        else:
            assert text == ""
        print("Offline decoder with Unicode profile: OK")


if __name__ == "__main__":
    verify()
