"""One local snapshot of the current Codex child tree. Never collect command arguments.

Codex 0.177.4 fills processId with a terminal handle, NOT an OS pid.
The two lists are deliberately separate. No attempt to match by name or guess a pid.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import subprocess
import sys
import time


def tree(root, parents, limit=64):
    selected = {root}
    current = {root}
    while current and len(selected) < limit:
        children = {pid for pid, parent in parents.items() if pid > 0 and parent in current} - selected
        current = set(sorted(children)[: limit - len(selected)])
        selected.update(current)
    return selected


def entry(name, pid, cpu, kb):
    label = name.replace("\\", "/").rsplit("/", 1)[-1]
    row = {
        "command": label
        if label and len(label) <= 64 and all(c.isalnum() or c in ".-_" for c in label)
        else "Process",
        "pid": pid,
        "rss_kb": kb,
    }
    if cpu is not None and math.isfinite(cpu) and cpu >= 0:
        row["cpu"] = round(cpu, 1)
    return row


def _mac(pid):
    def ps(*args):
        return subprocess.check_output(
            ["/bin/ps", *args],
            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
            text=True,
            errors="replace",
            stderr=subprocess.DEVNULL,
            timeout=2,
        ).splitlines()

    # First collect only numeric parent edges, then ask for names and metrics
    # exclusively within the active app-server. Verify the edges again.
    parents = {int(p): int(q) for p, q in (line.split() for line in ps("-ax", "-o", "pid=,ppid="))}
    own = tree(pid, parents)
    lines = ps("-p", ",".join(map(str, sorted(own))), "-o", "pid=,ppid=,%cpu=,rss=,comm=")
    fresh = {}
    rows = []
    for line in lines:
        parts = line.strip().split(maxsplit=4)
        if len(parts) != 5:
            continue
        p, parent, cpu, rss, name = parts
        if int(p) not in own or int(parent) != parents.get(int(p)):
            continue
        fresh[int(p)] = int(parent)
        rows.append(entry(Path(name.strip("()")).name, int(p), float(cpu), int(rss)))
    valid = tree(pid, fresh)
    return [row for row in rows if row["pid"] in valid] if pid in fresh else []


def _windows(pid):
    import ctypes as c
    from ctypes import wintypes as w

    class Process(c.Structure):
        _fields_ = [
            ("size", w.DWORD),
            ("usage", w.DWORD),
            ("pid", w.DWORD),
            ("heap", c.c_size_t),
            ("module", w.DWORD),
            ("threads", w.DWORD),
            ("parent", w.DWORD),
            ("priority", w.LONG),
            ("flags", w.DWORD),
            ("name", w.WCHAR * 260),
        ]

    class Memory(c.Structure):
        _fields_ = [
            ("size", w.DWORD),
            ("faults", w.DWORD),
            ("peak", c.c_size_t),
            ("rss", c.c_size_t),
            ("rest", c.c_size_t * 6),
        ]

    kernel = c.WinDLL("kernel32", use_last_error=True)

    def api(name, ret, *args):
        fn = getattr(kernel, name)
        fn.argtypes, fn.restype = args, ret
        return fn

    snapshot = api("CreateToolhelp32Snapshot", w.HANDLE, w.DWORD, w.DWORD)
    first = api("Process32FirstW", w.BOOL, w.HANDLE, c.POINTER(Process))
    next_process = api("Process32NextW", w.BOOL, w.HANDLE, c.POINTER(Process))
    close = api("CloseHandle", w.BOOL, w.HANDLE)
    open_process = api("OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
    times = api("GetProcessTimes", w.BOOL, w.HANDLE, *([c.POINTER(w.FILETIME)] * 4))
    memory = api("K32GetProcessMemoryInfo", w.BOOL, w.HANDLE, c.POINTER(Memory), w.DWORD)

    def edges():
        snap = snapshot(2, 0)
        if not snap or snap == c.c_void_p(-1).value:
            return {}, {}
        parents, names = {}, {}
        try:
            proc = Process()
            proc.size = c.sizeof(proc)
            active = first(snap, c.byref(proc))
            while active:
                parents[proc.pid], names[proc.pid] = proc.parent, proc.name
                active = next_process(snap, c.byref(proc))
        finally:
            close(snap)
        return parents, names

    def ticks(handle):
        fields = [w.FILETIME() for _ in range(4)]
        if not times(handle, *(c.byref(v) for v in fields)):
            return None
        return sum(v.dwLowDateTime + (v.dwHighDateTime << 32) for v in fields[2:])

    parents, names = edges()
    if pid not in parents:
        return []
    samples, rows = {}, []
    try:
        for child in tree(pid, parents):
            handle = open_process(0x1000 | 0x0010, False, child)  # query limited + read working set
            if handle:
                samples[child] = (handle, ticks(handle), time.monotonic())
        time.sleep(0.12)
        fresh, current = edges()
        valid = tree(
            pid, {p: q for p, q in fresh.items() if parents.get(p) == q and current[p] == names.get(p)}
        )
        for child, (handle, initial, start) in samples.items():
            if child not in valid:
                continue
            value = Memory()
            now, elapsed = ticks(handle), time.monotonic() - start
            if not memory(handle, c.byref(value), c.sizeof(value)):
                continue
            cpu = None if initial is None or now is None else (now - initial) / (100000 * elapsed)
            rows.append(entry(names[child], child, cpu, value.rss // 1024))
    finally:
        for handle, _, _ in samples.values():
            close(handle)
    return rows


def snapshot(process):
    if process is None or not getattr(process, "pid", None) or process.poll() is not None:
        return []
    try:
        if sys.platform == "darwin":
            rows = _mac(process.pid)
        elif os.name == "nt":
            rows = _windows(process.pid)
        else:
            return []
        if process.poll() is None:
            return sorted(rows, key=lambda r: (-r.get("cpu", 0), -r["rss_kb"], r["pid"]))
    except (ValueError, AttributeError, OSError, subprocess.SubprocessError):
        pass  # Terminal identities remain available even if the OS denies metrics.
    return []
