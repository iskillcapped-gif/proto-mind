"""Reviewed local ACP executables. Discovery never executes code or inspects login stores."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat


@dataclass(frozen=True)
class Agent:
    title: str
    names: tuple[str, ...]
    args: tuple[str, ...]
    login: str
    docs: str


AGENTS = {
    "cursor": Agent("Cursor", ("cursor-agent", "agent"), ("acp",), "agent login",
                    "https://prod.cursor.com/blog/jetbrains-acp"),
    "hermes": Agent("Hermes Agent", ("hermes", "hermes-acp"), ("acp",), "hermes setup",
                    "https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/acp.md"),
    "grok": Agent("Grok Build", ("grok",), ("--no-auto-update", "agent", "stdio"), "grok login",
                  "https://docs.grok.com/build/cli/headless-scripting"),
    "antigravity": Agent("Google Antigravity", ("agy",), ("acp",), "agy acp --login",
                         "https://antigravity.google/docs/cli/acp/"),
    "copilot": Agent("GitHub Copilot", ("copilot",), ("--acp", "--stdio"), "copilot",
                     "https://docs.github.com/en/copilot/reference/copilot-cli-reference/acp-server"),
    "kimi": Agent("Kimi Code", ("kimi",), ("acp",), "kimi login",
                  "https://moonshotai.github.io/kimi-cli/en/reference/kimi-acp.html"),
    "vibe": Agent("Mistral Vibe", ("vibe-acp",), (), "vibe",
                  "https://github.com/mistralai/mistral-vibe/blob/main/docs/acp-setup.md"),
    "opencode": Agent("OpenCode", ("opencode",), ("acp",), "opencode auth login",
                      "https://opencode.ai/docs/cli/acp/"),
    # For another client-compatible, standalone executable. No command strings,
    # shell expansion, user-supplied arguments or secrets in a launch profile.
    "stdio": Agent("ACP · stdio", (), (), "", "https://agentclientprotocol.com/"),
}


class AgentError(ValueError):
    """Only report stable error codes across the app boundary; never echo CLI output."""

    def __init__(self, code):
        self.code = code
        super().__init__("ACP: " + code)


def agent_info(kind):
    if not isinstance(kind, str) or kind not in AGENTS:
        raise AgentError("agent")
    return AGENTS[kind]


def _roots():
    home = Path.home()
    paths = [home / ".local/bin", home / ".cursor/bin", home / ".opencode/bin", home / ".antigravity/antigravity/bin"]
    if os.name == "nt":
        paths.extend([home / ".hermes/hermes-agent/venv/Scripts", home / "AppData/Local/Microsoft/WinGet/Links",
                      home / "AppData/Local/Programs", home / "scoop/shims", home / ".cargo/bin"])
    else:
        paths.extend([home / ".hermes/hermes-agent/venv/bin", home / ".cargo/bin",
                      Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin")])
    # Relative PATH entries must never make a project file a candidate.
    for item in os.environ.get("PATH", "").split(os.pathsep):
        if item and Path(item).is_absolute() and not item.startswith(("//", "\\\\")):
            paths.append(Path(item))
    return list(dict.fromkeys(paths))


def arguments(kind, path):
    options = agent_info(kind)
    if kind == "hermes" and Path(path).stem.lower() == "hermes-acp":
        return []
    return list(options.args)


def catalog():
    rows = []
    roots = _roots()
    for key, info in AGENTS.items():
        choices = (p / (name + (".exe" if os.name == "nt" else "")) for name in info.names for p in roots)
        path = next((str(p) for p in choices if p.is_file() and os.access(p, os.X_OK)), "")
        rows.append({"agent": key, "title": info.title, "path": path, "login": info.login,
                     "docs": info.docs, "args": arguments(key, path)})
    return rows


def inspect_program(kind, path):
    info = agent_info(kind)
    if (not isinstance(path, str) or not 1 <= len(path) <= 4096 or any(ord(c) < 32 for c in path)
            or path.startswith(("//", "\\\\")) or not Path(path).is_absolute()
            or ".." in Path(path).parts):
        raise AgentError("path")
    if os.name == "nt" and (Path(path).suffix.lower() != ".exe" or ":" in path[2:]):
        raise AgentError("path")
    try:
        resolved = Path(path).resolve(strict=True)
        if not resolved.is_file() or not os.access(resolved, os.X_OK):
            raise AgentError("path")
        with resolved.open("rb") as stream:
            before = os.fstat(stream.fileno())
            if (not stat.S_ISREG(before.st_mode) or not 0 < before.st_size < 1024**3
                    or os.name != "nt" and before.st_mode & stat.S_IWOTH):
                raise AgentError("path")
            hasher = hashlib.sha256()
            while block := stream.read(512 * 1024):
                hasher.update(block)
            after = os.fstat(stream.fileno())
            if (before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns or
                    not os.path.samestat(after, os.stat(path))):
                raise AgentError("changed")
    except (OSError, RuntimeError):
        raise AgentError("path") from None
    return {"agent": kind, "path": path, "resolved": str(resolved), "digest": hasher.hexdigest(),
            "title": info.title, "args": arguments(kind, path)}


def checked(value):
    if not isinstance(value, dict):
        raise AgentError("missing")
    proof = inspect_program(value.get("agent"), value.get("path"))
    if proof != value:
        raise AgentError("changed")
    return proof


def environment(program):
    if os.name == "nt":
        from proto_mind.windows_process import base_environment
        env = base_environment(user=True)
    else:
        env = {k: v for k, v in os.environ.items() if k in {
            "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "SHELL", "SSL_CERT_FILE",
        }}
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    # Use the CLI's own login in the OS user profile. No borrowed API keys,
    # PM account directories, bridge variables, PYTHONPATH, or Node hooks.
    env["PATH"] = os.pathsep.join(dict.fromkeys(
        [str(Path(program["path"]).parent), *env["PATH"].split(os.pathsep), str(Path.home() / ".local/bin")]))
    if program["agent"] == "cursor":
        # Credential setup belongs to the operator's Terminal, never to discovery or a turn.
        env["NO_OPEN_BROWSER"] = "1"
    env.update(NO_COLOR="1", PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    return env


def dispatch(params):
    try:
        op = params.get("op")
        if op == "catalog":
            return {"agents": catalog()}
        if op == "inspect":
            return {"program": inspect_program(params.get("agent"), params.get("path"))}
        if op == "probe":
            from proto_mind.native_acp import ACPTransport
            return {"metadata": ACPTransport(params.get("program")).probe()}
        raise AgentError("command")
    except AgentError as exc:
        return {"error": exc.code}
    except Exception:
        return {"error": "failed"}
