"""Automation bridge protocol for both desktops.

The UI owns the protected store. One dedicated bridge handles exactly one
claim -> probe -> execute sequence. Each step requires the committed outcome of
the preceding one. Sources and credentials are never echoed in control frames.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import imaplib
import json
from time import time

from proto_mind import automation_jobs as jobs, automation_models as models
from proto_mind.automation_intent import parse
from proto_mind.automation_schedule import Invalid, schedule, next_slot, local_signature
from proto_mind.automation_sources import validate_source, read_source, digest
from proto_mind.native_documents import read_bytes
from proto_mind.platform_files import os


def _folder(reader, fd):
    st = os.fstat(fd)
    return digest(json.dumps([str(reader.root), st.st_dev, st.st_ino]))


def workspace(backend, spec, expected=None):
    if not spec["project"]:
        if expected:
            raise Invalid("folder")
        return None, ""
    try:
        reader = backend.workspace({"workspace_root": spec["project"]})
        with reader._directory() as fd:
            ref = _folder(reader, fd)
            if expected is not None and expected != ref:
                raise Invalid("folder")
            return reader, ref
    except (ValueError, OSError):
        raise Invalid("folder") from None


def publish_report(reader, job, text):
    """Only the fixed output selected by the operator; model output never becomes a path."""
    receipt = job["pending"]
    date = datetime.fromtimestamp(receipt["time"], timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    name = f"PM-{date}-{receipt['id']}.md"
    reader._relative(name)
    payload = (text.rstrip() + "\n").encode()
    with reader._directory() as fd:
        if job["folder"] != _folder(reader, fd):
            raise Invalid("folder")
        # Do not overwrite any file, even on a duplicate completion callback.
        handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.fsync(fd)
    if read_bytes(reader, name) != payload:
        raise Invalid("output")
    return str(reader.root / name)


def _stage(backend, job, sample=None):
    backend.automation_ticket = (deepcopy(job), sample)


def _take(backend, job, state):
    ticket = getattr(backend, "automation_ticket", None)
    if not ticket or not job["pending"] or job["pending"]["state"] != state or ticket[0] != job:
        raise Invalid("stale")
    backend.automation_ticket = None
    return ticket[1]


def _prepare(backend, params, now):
    prior = jobs.validated(params["job"]) if params.get("job") else None
    spec = jobs.specification(params["spec"])
    reader, folder = workspace(backend, spec)
    validate_source(spec, reader)
    if spec["source"] == "file":
        try:
            if reader.read_file(spec["target"])["truncated"]:
                raise Invalid("size")
        except Invalid:
            raise
        except Exception:
            raise Invalid("file") from None
    try:
        owner = models.owner(backend, spec, params, preparing=True)
    except Invalid:
        raise
    except Exception:
        raise Invalid("account") from None
    return {"job": jobs.edited(spec, now, owner, folder, prior)}


def _probe(backend, job, params, now):
    _take(backend, job, "checking")
    spec = job["spec"]
    try:
        reader, _ = workspace(backend, spec, job["folder"])
        validate_source(spec, reader)
        if spec["provider"] in models.CLOUD and params.get("consent") is not True:
            raise Invalid("consent")
        sample = read_source(spec, reader, job["seen"], params.get("password", ""),
                             deferred=job.get("deferred", ()))
    except imaplib.IMAP4.error:
        return jobs.failed(job, now(), "mail_access")
    except Invalid as exc:
        return jobs.failed(job, now(), str(exc), pause=str(exc) not in {"network", "http", "content"})
    except Exception:
        return jobs.failed(job, now(), "file" if spec["source"] == "file" else "network",
                           pause=spec["source"] == "file")
    result = jobs.reserve(job, sample, now())
    if result["job"]["pending"]:
        _stage(backend, job, sample)
    return result


def _execute(backend, job, params, now):
    sample = _take(backend, job, "working")
    spec = job["spec"]
    try:
        workspace(backend, spec, job["folder"])
        answer = models.run(backend, job, params, sample)
        if not isinstance(answer, str) or "\0" in answer:
            raise ValueError("response")
        answer = answer.strip()
        if not answer and spec["provider"] != "none":
            raise ValueError("empty")
    except Invalid as exc:
        return jobs.failed(job, now(), str(exc))
    except Exception:
        # May already have been delivered. Do not forward provider or source error bodies.
        return jobs.failed(job, now(), "provider", uncertain=True)
    quiet = spec["provider"] != "none" and answer == models.QUIET
    path = ""
    if spec["action"] == "report" and not quiet:
        try:
            if backend.closing.is_set():
                raise Invalid("stopped")
            reader, _ = workspace(backend, spec, job["folder"])
            path = publish_report(reader, job, answer)
        except Exception:
            return jobs.failed(job, now(), "output", uncertain=True, result=answer)
    return jobs.complete(job, sample, answer, now(), quiet=quiet, path=path)


def transition(backend, params, *, clock=time):
    now = lambda: int(clock())
    op = params.get("op")
    if op == "clock":
        return {"location": local_signature(now())}
    if op == "parse":
        return {"draft": parse(params.get("text"), now())}
    if op == "preview":
        stamp = next_slot(schedule(params.get("schedule")), now())
        if stamp is None:
            raise Invalid("past")
        return {"next": stamp}
    if op == "save":
        return _prepare(backend, params, now())
    job = jobs.validated(params["job"])
    if op == "begin":
        if getattr(backend, "automation_ticket", None) is not None:
            raise Invalid("busy")
        receipt = jobs.claim(job, now(), params.get("manual") is True)
        if receipt["job"]["pending"]:
            _stage(backend, receipt["job"])
        return receipt
    if op == "probe":
        return _probe(backend, job, params, now)
    if op == "execute":
        return _execute(backend, job, params, now)
    return jobs.control(job, op, now())


def dispatch(backend, params, request_id):
    if backend.closing.is_set() or not backend.busy.acquire(blocking=False):
        return {"error": "busy"}
    try:
        if params.get("op") == "execute":
            backend.active_provider = params["job"]["spec"]["provider"]
            backend.active_request = request_id
        return transition(backend, params)
    except Invalid as exc:
        return {"error": str(exc)}
    except Exception:
        return {"error": "invalid"}
    finally:
        backend.active_provider = backend.active_request = None
        backend.active_claude = backend.active_api = None
        backend.busy.release()
