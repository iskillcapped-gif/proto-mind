"""Review an isolated repair and transfer exactly the patch the person saw."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from proto_mind.native_workspace import SKIP_NAMES
from proto_mind.native_worktrees import git, main_checkout

MAX_PATCH = 512 * 1024
MAX_PATHS = 120


def worktree_parent(state: Path) -> Path:
    namespace = hashlib.sha256(str(state.resolve()).encode()).hexdigest()[:16]
    return state.resolve().parent / "ProtoMindWorktrees" / namespace


def check_checkout(state: Path, checkout: Path) -> Path:
    source = main_checkout(checkout)
    if (source is None or checkout.parent != worktree_parent(state)
            or not re.fullmatch("[a-f0-9]{32}", checkout.name)
            or git(checkout, "branch", "--show-current") != "codex/pm-" + checkout.name[:12]):
        raise ValueError("Show Me requires the original isolated checkout.")
    return source


def _run(root, *args, patch=None, difference=False):
    env = {name: value for name, value in os.environ.items() if name in {"PATH", "HOME", "TMPDIR", "LANG"}}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_LITERAL_PATHSPECS="1", GIT_OPTIONAL_LOCKS="0")
    binary = "/usr/bin/git"
    if os.name == "nt":
        from proto_mind.windows_process import base_environment, git_executable
        binary = git_executable()
        env.update(base_environment())
    result = subprocess.run([binary, "-C", str(root), "-c", "core.hooksPath=" + os.devnull,
                             "-c", "core.fsmonitor=false", "-c", "diff.noprefix=false", *args],
                            env=env, input=patch, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=35,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode not in ((0, 1) if difference else (0,)):
        raise ValueError("The Git operation failed. Inspect both folders before retrying.")
    if len(result.stdout) > MAX_PATCH:
        raise ValueError("Large repair. Review it manually in the isolated folder.")
    return result.stdout


def _paths(root, *args):
    return [s.decode() for s in _run(root, *args).split(b"\0") if s]


def _safe_path(root: Path, name: str) -> None:
    path = root / name
    if (not name or name.startswith("/") or any(ord(char) < 32 for char in name)
            or (os.name == "nt" and (":" in name or "\\" in name or any(
                part.endswith((" ", ".")) or os.path.isreserved(part) for part in name.split("/"))))
            or any("\u202a" <= char <= "\u202e" or "\u2066" <= char <= "\u2069" for char in name)
            or any(part.casefold() in SKIP_NAMES | {"..", ".git", ".ssh", ".gnupg"}
                   or part.casefold().startswith(".env") for part in Path(name).parts)
            or path.suffix.lower() in {".key", ".p12", ".pem"} or path.resolve() != path
            or (path.exists() and (not path.is_file() or path.stat().st_size > 4 * 1024 * 1024))):
        raise ValueError("This repair contains a special or private path. Inspect the separate folder manually.")


def _patch(checkout: Path, base: str, source: Path, selected: dict) -> tuple[list[str], bytes]:
    changed = _paths(checkout, "diff", "--no-renames", "--name-only", "-z", base, "--")
    added = _paths(checkout, "ls-files", "--others", "--exclude-standard", "-z")
    modified, local = [], b""
    if selected:
        from proto_mind.native_show_me_sources import local_patch
        modified, local = local_patch(source, checkout, selected)
        changed = [name for name in changed if name not in selected]
        added = [name for name in added if name not in selected]
    paths = sorted(set(changed + added + modified))
    if len(paths) > MAX_PATHS:
        raise ValueError("Too many files. Review the separate folder manually.")
    for name in paths:
        _safe_path(checkout, name)
    # Untracked files belong in the review too. Never stage anything, even in
    # the task checkout. Keep the exact bytes including final line endings.
    opts = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--full-index",
            "--src-prefix=a/", "--dst-prefix=b/")
    patch = (_run(checkout, "diff", *opts, base, "--", *changed) if changed else b"") + local
    if len(patch) > MAX_PATCH:
        raise ValueError("Large repair. Review it manually in the isolated folder.")
    for name in added:
        patch += _run(checkout, "diff", "--no-index", *opts, "--", os.devnull, name, difference=True)
        if len(patch) > MAX_PATCH:
            raise ValueError("Large repair. Review it manually in the isolated folder.")
    if (re.search(rb"^(?:Binary files |GIT binary patch|(?:old mode|new mode|new file mode|deleted file mode) (?:120000|160000))", patch, re.M)
            or b"\0" in patch or b"\x1b" in patch or len(paths) != len(re.findall(rb"^diff --git ", patch, re.M))):
        raise ValueError("Only complete text patches can be applied here. Inspect the separate folder manually.")
    return paths, patch


def _unchanged(source: Path, base: str, paths: list[str]) -> bool:
    if git(source, "rev-parse", "HEAD") != base:
        return False
    if not paths:
        return True
    # An index entry marked assume-unchanged or skip-worktree can hide a
    # different working file even from 'git status'. Leave it to the owner.
    tracked = _paths(source, "ls-files", "-v", "-z", "--", *paths)
    if any(not entry.startswith("H ") for entry in tracked):
        return False
    return not _run(source, "status", "--porcelain", "-z", "--untracked-files=all", "--ignored", "--", *paths)


def review(state: Path, checkout: Path, params: dict, *, apply: bool) -> dict:
    main = check_checkout(state, checkout)
    requested = params.get("source_project")
    if not isinstance(requested, str) or not Path(requested).is_absolute():
        raise ValueError("The original Git checkout is missing.")
    source = Path(requested)
    if (source == checkout or source.resolve(strict=True) != source
            or source != main and main_checkout(source) != main):
        raise ValueError("The original Git checkout changed. Inspect the folders before applying.")
    base = params.get("base_commit")
    if (not isinstance(base, str)
            or not re.fullmatch("[a-f0-9]{40,64}", base) or git(checkout, "rev-parse", "HEAD") != base):
        raise ValueError("The repair branch or its starting point changed. Review it manually.")
    selected = params.get("local_sources", {})
    if not isinstance(selected, dict):
        raise ValueError("Invalid local file selection.")
    paths, patch = _patch(checkout, base, source, selected)
    baseline = json.dumps(selected, sort_keys=True).encode()
    digest = hashlib.sha256(b"\0".join([bytes(source), bytes(checkout), base.encode(), baseline, patch])).hexdigest()
    result = {"files": paths, "patch": patch.decode(), "digest": digest, "applied": False, "ready": False}
    if not patch and not apply:
        return result
    if apply and (not patch or params.get("reviewed_digest") != digest):
        raise ValueError("The repair changed after preview. Review it again.")
    for name in paths:
        _safe_path(source, name)
    # Other local edits are fine. Refuse overlapping paths even if Git thinks
    # context would match. git apply without --index keeps staging untouched.
    if not _unchanged(source, base, [name for name in paths if name not in selected]):
        if apply:
            raise ValueError("The original project has changed. No patch was applied.")
        return result
    _run(source, "apply", "--check", "--whitespace=nowarn", "-", patch=patch)
    result["ready"] = True
    if apply:
        _run(source, "apply", "--whitespace=nowarn", "-", patch=patch)
        _run(source, "apply", "--reverse", "--check", "--whitespace=nowarn", "-", patch=patch)
        result.update(applied=True, ready=False)
    return result
