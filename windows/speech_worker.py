"""Local streaming recognition in a separate process. No audio files or network."""

from __future__ import annotations

import ctypes as c
import json
import os
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DLL = ROOT / "voice" / "libvosk.dll"


def native(library=DEFAULT_DLL):
    if os.name != "nt":
        raise OSError("The packaged voice engine runs on Windows.")
    with os.add_dll_directory(str(library.parent)):
        api = c.CDLL(str(library))

    def bind(name, restype, *args):
        method = getattr(api, "vosk_" + name)
        method.argtypes = list(args)
        method.restype = restype

    P, S, I = c.c_void_p, c.c_char_p, c.c_int
    bind("set_log_level", None, I)
    bind("model_new", P, S)
    bind("model_free", None, P)
    bind("recognizer_new", P, P, c.c_float)
    bind("recognizer_accept_waveform", I, P, S, I)
    bind("recognizer_partial_result", S, P)
    bind("recognizer_result", S, P)
    bind("recognizer_final_result", S, P)
    bind("recognizer_reset", None, P)
    bind("recognizer_free", None, P)
    api.vosk_set_log_level(-1)
    return api


class Decoder:
    def __init__(self, folder, lib=DEFAULT_DLL):
        self.api = api = native(lib)
        # Kaldi accepts an ANSI path on some Windows builds. The language
        # pack directory can be under a non-Latin user name. Only this child
        # changes cwd and the library was already loaded by absolute path.
        os.chdir(folder)
        self.model = api.vosk_model_new(b".")
        self.recognizer = None
        if not self.model:
            raise ValueError("The language pack cannot be loaded.")
        self.recognizer = api.vosk_recognizer_new(self.model, 16000)
        if not self.recognizer:
            self.close()
            raise ValueError("The offline recognizer could not start.")

    def decode(self, pcm):
        if pcm is None:
            self.api.vosk_recognizer_reset(self.recognizer)
            return "", True
        if not pcm:
            value = self.api.vosk_recognizer_final_result(self.recognizer)
            self.api.vosk_recognizer_reset(self.recognizer)
            return json.loads(value)["text"], True
        if len(pcm) % 2:
            raise ValueError("Expected mono 16-bit PCM.")
        result = self.api.vosk_recognizer_accept_waveform(self.recognizer, pcm, len(pcm))
        if result == 1:
            return json.loads(self.api.vosk_recognizer_result(self.recognizer))["text"], True
        if result < 0:
            raise ValueError("The recognizer could not process this audio.")
        return json.loads(self.api.vosk_recognizer_partial_result(self.recognizer))["partial"], False

    def close(self):
        if self.recognizer:
            self.api.vosk_recognizer_free(self.recognizer)
        if self.model:
            self.api.vosk_model_free(self.model)
        self.model = self.recognizer = None


def main():
    decoder = Decoder(Path(sys.argv[1]))
    try:
        print('{"ready":true}', flush=True)
        last = None
        while header := sys.stdin.buffer.read(8):
            epoch, n = struct.unpack("<Ii", header)
            if not -1 <= n <= 64000:
                raise ValueError("Invalid sample count.")
            pcm = sys.stdin.buffer.read(n) if n >= 0 else None
            if n > 0 and len(pcm) != n:
                break
            value, complete = decoder.decode(pcm)
            if complete or value != last:
                print(json.dumps(dict(epoch=epoch, text=value, final=complete, flushed=n == 0)), flush=True)
            last = "" if complete else value
    finally:
        decoder.close()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, KeyError, struct.error):
        raise SystemExit(1) from None
