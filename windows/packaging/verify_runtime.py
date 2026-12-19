"""Run from the freshly assembled embedded interpreter only, with throwaway data."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import av
import claude_agent_sdk
import docx
import openpyxl
import pptx
import pypdfium2
import pyte
import reportlab
import winpty
from PySide6.QtCore import qVersion
from PySide6.QtMultimedia import QAudioSink
from PySide6.QtPdf import QPdfDocument
from PySide6.QtTextToSpeech import QTextToSpeech
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebSockets import QWebSocket
from PySide6.QtWidgets import QApplication

from proto_mind.native_bridge import NativeBackend
from proto_mind.recall_vectors import table
from proto_mind.native_claude import environment, executable
from proto_mind.native_documents import environment as document_environment
from windows.appearance import artwork
from windows.bridge import ROOT, runtime
from windows.live_rtc import PEER
from windows.design import setup
from windows.storage import Profile
from windows.voice_preview import public_examples


def verify_cpp_runtime():
    """Don't accidentally rely on the build runner's global MSVC installation."""
    import ctypes
    from ctypes import wintypes as w

    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = dll.GetModuleHandleW
    handle.argtypes = [w.LPCWSTR]
    handle.restype = w.HMODULE
    filename = dll.GetModuleFileNameW
    filename.argtypes = [w.HMODULE, w.LPWSTR, w.DWORD]
    filename.restype = w.DWORD
    paths = []
    for name in ("msvcp140", "msvcp140_1", "msvcp140_2", "vcruntime140", "vcruntime140_1", "concrt140"):
        module = handle(name + ".dll")
        if not module:
            continue
        location = ctypes.create_unicode_buffer(32768)
        if not filename(module, location, len(location)):
            raise ctypes.WinError(ctypes.get_last_error())
        path = Path(location.value).resolve().relative_to(ROOT.resolve())
        paths.append(str(path))
    assert any(path.lower().endswith("msvcp140.dll") for path in paths)
    print("Private MSVC runtime", paths)


def verify_codex_threads(state):
    """Request actual policies from the packaged CLI. Never issue turn/start."""
    from proto_mind.native_codex import (
        CodexRPC,
        CodexSubscription,
        find_codex_executable,
    )
    from proto_mind.native_workspace_tools import COMPUTER_TOOLS, TOOLS

    client = CodexSubscription(state)
    try:
        for policy in ("chat", "project", "review", "full_access"):
            rpc = (
                client.connect()
                if policy == "chat"
                else CodexRPC(find_codex_executable(), client.home, client.workspace,
                              full_access=policy == "full_access", project=policy == "project", review=policy == "review")
            )
            try:
                settings = dict(
                    cwd=str(client.workspace),
                    sandbox="danger-full-access" if policy == "full_access" else "read-only",
                    approvalPolicy="never",
                    baseInstructions="Test mode",
                    developerInstructions="No user task",
                    ephemeral=False,
                )
                if policy == "full_access":
                    settings["dynamicTools"] = TOOLS + COMPUTER_TOOLS
                if policy == "project":
                    settings.update(sandbox="workspace-write", approvalPolicy="on-request", approvalsReviewer="user")
                result = rpc.request("thread/start", settings)
                assert client._validate_thread_policy(result, None, client.workspace, "chat" if policy == "review" else policy)
                print("Signed out Codex thread preparation and policy verified", policy)
            finally:
                rpc.close()
    finally:
        client.close()


def verify_documents(backend, project):
    project.mkdir()
    sample = "Привет"

    def call(method, **kw):
        return backend.dispatch(method, kw, lambda _: None, str(uuid4()))

    for kind, spec in (
        ("docx", dict(paragraphs=[sample])),
        ("xlsx", dict(sheets=[dict(name="Лист", rows=[["Name", "Value"], [sample, 12]])])),
        ("pptx", dict(slides=[dict(title="PM", bullets=[sample])])),
        ("pdf", dict(paragraphs=[sample])),
    ):
        path = "Документ." + kind
        params = dict(workspace_root=str(project), path=path)
        saved = call("document_create", **params, content=spec)
        assert saved["saved"] and saved["bytes"] > 0
        if kind == "pdf":
            pdf = dict(path=str(project / path), expected_sha256=saved["sha256"])
            page = call("pdf_preview", **pdf, pages=[1])
            assert sample in page["pages"][0]["text"]
            assert call("pdf_render_page", **pdf, page=1)["png_sha256"]
        else:
            assert sample in str(call("document_read", **params)["content"])
        print("Saved and reopened", kind, "with Unicode path and contents")


assert ROOT == Path.cwd()
assert all(Path(d).is_relative_to(ROOT) for d in sys.path)
# Verify every imported extension comes from the checkout staged by this build.
for module in (claude_agent_sdk, pypdfium2, pyte, winpty, openpyxl, pptx, docx, reportlab, av):
    assert Path(module.__file__).resolve().is_relative_to(ROOT)
for widget in (QWebEngineView, QPdfDocument, QAudioSink, QWebSocket):
    assert widget.staticMetaObject.className()
app = QApplication([])
setup(app)
assert all(not artwork(kind, 262).isNull() for kind in ("cube", "pulse"))
print("Verified themed Pulse and cube artwork")
assert len(public_examples()) == 15
print("Voice preview catalog in the standalone application verified")
print("Embedded Qt", qVersion(), "and Windows components loaded")
verify_cpp_runtime()
# EOF closes the peer after its initial offer. There is no API request,
# microphone or desktop capture. Do not log SDP or host candidates.
offer = json.loads(subprocess.run(
    [runtime(), "-I", "-B", "-u", str(PEER)], input=b"", capture_output=True, timeout=25, check=True,
).stdout)
assert offer["op"] == "offer" and "H264/90000" in offer["sdp"] and "opus/48000" in offer["sdp"]
del offer
print("Live WebRTC helper launched with Opus and H.264")
print("TTS backends", QTextToSpeech.availableEngines())
from windows.speech_worker import native

native()
env = dict(os.environ)
with tempfile.TemporaryDirectory(prefix="PM Проверка ") as temp:
    folder = Path(temp)
    profile = Profile(folder / "local")
    profile.prepare()
    from windows.history_cipher import convert_database
    from windows.storage import Store
    test = Store(profile)
    key = test.create()
    test.update(key, draft="Private · Пример 321")
    test.close()
    for enable in (True, False):
        convert_database(profile.root, enable)
        test = Store(profile)
        assert test.chat(key).draft == "Private · Пример 321"
        test.close()
    print("Embedded SQLCipher and Windows DPAPI round trip OK")
    os.environ["PROTO_MIND_CODEX_EXECUTABLE"] = str(ROOT / "codex/bin/codex.exe")
    print(
        subprocess.check_output(
            [os.environ["PROTO_MIND_CODEX_EXECUTABLE"], "--version"], timeout=30, text=True
        ).strip()
    )
    print(
        subprocess.check_output(
            [str(executable()), "--version"], env=environment(profile.state), timeout=30, text=True
        ).strip()
    )
    print("Document packages", document_environment()["packages"])
    verify_codex_threads(folder / "Policy")
    backend = NativeBackend(profile.core, profile.state)
    try:
        result = backend.dispatch("account_status", {}, lambda _: None, str(uuid4()))
        assert result["connected"] is False and result["auth_type"] == "signed_out"
        print("Local Codex stdio handshake, isolated unsigned profile: OK")
        assert backend.dispatch("claude_status", {}, lambda _: None, str(uuid4())) == {
            "installed": True,
            "connected": False,
        }
        result = backend.dispatch(
            "process",
            dict(conversation_id=str(uuid4()), provider="mock", text="Hello, Windows"),
            lambda _: None,
            str(uuid4()),
        )
        assert "Hello, Windows" in result["text"]
        print("Embedded offline conversation: OK")
        assert table() is not None, "Missing or damaged packaged memory vectors"
        print("Offline project recall table: OK")
        verify_documents(backend, folder / "Работа")
    finally:
        backend.close()
