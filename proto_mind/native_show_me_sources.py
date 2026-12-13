"""Opt-in local edits for a Show Me checkout. Neither Git index is a snapshot."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import tempfile

from proto_mind.native_show_me_review import _paths, _run, _safe_path
from proto_mind.native_worktrees import create, git

_CODE = frozenset((
    ".swift .m .mm .h .c .cc .cpp .hpp .cs .go .rs .java .kt .kts .scala .py .pyi .rb .php .lua "
    ".ts .tsx .mts .js .mjs .cjs .jsx .vue .astro .svelte .html .css .scss .sass .less .sql .sh "
    ".dart .ex .exs .elm .clj .fs .r .zig .nim .jl .hs .pl .xml .storyboard .xib .strings .xcstrings"
).split())
_TRACKED_TEXT = frozenset(".md .txt .toml .yaml .yml .json .plist .xcconfig .pbxproj".split())
_MAX_FILES = 256
_MAX_FILE_BYTES = 1024 * 1024
_MAX_TOTAL = 16 * _MAX_FILE_BYTES


@dataclass(frozen=True)
class LocalFile:
    content: bytes | None
    executable: bool = False

    @property
    def stamp(self) -> str:
        if self.content is None:
            return "removed"
        return ("x-" if self.executable else "f-") + hashlib.sha256(self.content).hexdigest()

    def write(self, path: Path) -> None:
        if self.content is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.content)
        path.chmod(0o755 if self.executable else 0o644)


def _read(root: Path, name: str) -> LocalFile:
    _safe_path(root, name)
    file = root / name
    if not file.exists():
        return LocalFile(None)
    if file.stat().st_size > _MAX_FILE_BYTES:
        raise ValueError("Local changes require small text files.")
    raw = file.read_bytes()
    if b"\0" in raw or len(raw) > _MAX_FILE_BYTES:
        raise ValueError("Only small text files can be included.")
    raw.decode("utf-8")
    return LocalFile(raw, bool(file.stat().st_mode & 0o111))


def _eligible(name: str, tracked: bool) -> bool:
    path = Path(name)
    if (len(name.encode()) > 512 or any(p.startswith(".") for p in path.parts)
            or any(t in path.name.lower() for t in ("credentials", "secrets", "private_key", "passwords"))):
        return False
    return path.suffix.lower() in _CODE or (tracked and path.suffix.lower() in _TRACKED_TEXT)


def _capture(root: Path, selected: dict | None = None) -> tuple[dict[str, LocalFile], int]:
    # Never recurse through ignored folders or open arbitrary untracked documents.
    modified = set(_paths(root, "diff", "--no-renames", "--name-only", "-z", "HEAD", "--"))
    new = set(_paths(root, "ls-files", "--others", "--exclude-standard", "-z"))
    entries = sorted(modified | new)
    if selected is not None and (not isinstance(selected, dict) or not selected or len(selected) > _MAX_FILES):
        raise ValueError("Select local files again.")
    remaining = _MAX_TOTAL
    files = {}
    for name in entries:
        if selected is not None and name not in selected:
            continue
        if not _eligible(name, name in modified) or len(files) >= _MAX_FILES:
            continue
        try:
            local = _read(root, name)
        except (OSError, ValueError, RuntimeError):
            continue
        size = len(local.content or b"")
        if size <= remaining:
            files[name] = local
            remaining -= size
    if selected is not None and {p: f.stamp for p, f in files.items()} != selected:
        raise ValueError("The selected local files changed. Refresh the list and review them again.")
    return files, len(entries) - len(files)


def catalog(root: Path) -> dict:
    if Path(git(root, "rev-parse", "--show-toplevel")).resolve(strict=True) != root:
        raise ValueError("Choose the Git project root.")
    base = git(root, "rev-parse", "--verify", "HEAD")
    files, skipped = _capture(root)
    return dict(base=base, skipped=skipped, files=[
        dict(path=p, stamp=f.stamp, bytes=len(f.content or b"")) for p, f in files.items()
    ])


def include(reader, parent: Path, params: dict) -> dict:
    root = reader.root
    base = params.get("base_commit")
    if git(root, "rev-parse", "HEAD") != base:
        raise ValueError("The project commit changed. Refresh the local files.")
    initial, _ = _capture(root, params.get("local_sources", {}))
    copy = create(reader, parent)
    checkout = Path(copy["path"])
    if copy["base_commit"] != base or checkout == root:
        raise ValueError("The project changed before the copy could be created.")
    for name, local in initial.items():
        _safe_path(checkout, name)
        local.write(checkout / name)
    if any(_read(checkout, name) != local for name, local in initial.items()):
        raise ValueError("Could not verify local edits in the separate checkout.")
    return dict(copy, uncommitted_changes_copied=True, local_file_count=len(initial),
                notice="Independent checkout with the selected local files. The original and its index are untouched.")


def local_patch(source: Path, checkout: Path, selected: dict) -> tuple[list[str], bytes]:
    # Regenerate the baseline only if original bytes and modes still match.
    # A scratch comparison avoids committing or staging the operator's edits,
    # even temporarily. Only changes relative to those edits are shown.
    initial, _ = _capture(source, selected)
    changed = []
    with tempfile.TemporaryDirectory(prefix="pm-local-review-") as folder:
        temp = Path(folder)
        (temp / "a").mkdir()
        (temp / "b").mkdir()
        for name, before in initial.items():
            after = _read(checkout, name)
            if before == after:
                continue
            changed.append(name)
            before.write(temp / "a" / name)
            after.write(temp / "b" / name)
        if not changed:
            return [], b""
        return changed, _run(temp, "diff", "--no-index", "--no-prefix", "--full-index", "--no-color",
                             "--no-ext-diff", "--no-textconv", "--no-renames", "--", "a", "b", difference=True)
