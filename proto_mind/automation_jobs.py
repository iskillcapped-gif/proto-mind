"""Pure schedule transitions. A desktop must durably persist each receipt before advancing it."""
from __future__ import annotations

from copy import deepcopy
from uuid import UUID, uuid4

from proto_mind.automation_schedule import Invalid, schedule, day_key, next_slot, local_signature, recalculate
from proto_mind.automation_sources import MAX_ITEMS, digest, clip

VERSION = 1
HISTORY = 30
MAX_OUTPUT = 12_000
MAX_JOBS = 48


def string(value, limit, error, *, required=False):
    if (not isinstance(value, str) or len(value) > limit or "\0" in value
            or required and not value.strip()):
        raise Invalid(error)
    return value.strip()


def specification(value):
    if not isinstance(value, dict):
        raise Invalid("spec")
    # Strict allowlist. A request can contain a credential but a specification never does.
    clean = {
        "title": string(value.get("title"), 100, "title", required=True),
        "instruction": string(value.get("instruction"), 4000, "instruction", required=True),
        "schedule": schedule(value.get("schedule")),
    }
    for name, choices, default in (
        ("source", ("none", "web", "mail", "github", "freelancehunt", "file"), "none"),
        ("provider", ("none", "codex", "claude", "ollama", "api"), "none"),
        ("notify", ("changes", "always", "silent"), "changes"),
        ("action", ("read", "report"), "read"),
    ):
        clean[name] = value.get(name, default)
        if clean[name] not in choices:
            raise Invalid(name)
    for name in ("economy", "catch_up"):
        clean[name] = value.get(name, True)
        if type(clean[name]) is not bool:
            raise Invalid("spec")
    limit = value.get("limit", 12)
    if type(limit) is not int or not 1 <= limit <= 288:
        raise Invalid("limit")
    clean["limit"] = limit
    src, provider = clean["source"], clean["provider"]
    clean["project"] = string(value.get("project", ""), 4096, "project")
    if (src == "file" or clean["action"] == "report") and not clean["project"]:
        raise Invalid("project")
    clean["target"] = (string(value.get("target", ""), 2048, src, required=True)
                       if src in {"file", "web", "mail", "github"} else "")
    clean["host"] = (string(value.get("host", "imap.gmail.com"), 253, "host", required=True).lower()
                     if src == "mail" else "")
    clean["model"] = (string(value.get("model", ""), 160, "model", required=provider in {"ollama", "api"})
                      if provider != "none" else "")
    clean["effort"] = string(value.get("effort", ""), 40, "model") if provider in {"codex", "claude"} else ""
    clean["connection"] = string(value.get("connection", ""), 100, "api", required=True) if provider == "api" else ""
    clean["account"] = ""
    if provider == "codex" and value.get("account"):
        try:
            clean["account"] = str(UUID(value["account"]))
        except (ValueError, TypeError, AttributeError):
            raise Invalid("account") from None
    return clean


def revision(job):
    job["revision"] = str(uuid4())
    return job


def edited(spec, now, owner, folder, prior=None):
    if prior and prior["pending"]:
        raise Invalid("busy")
    stamp = next_slot(spec["schedule"], now)
    if stamp is None:
        raise Invalid("past")
    prior = prior or {}
    old = prior.get("spec", {})
    same_input = (owner == prior.get("owner") and folder == prior.get("folder")
                  and all(old.get(k) == spec[k] for k in (
                      "project", "source", "target", "host", "instruction", "provider", "account", "connection",
                      "model", "effort", "action")))
    if old.get("schedule") == spec["schedule"] and prior["next"] and prior["next"] > now:
        stamp = prior["next"]
    day = day_key(now, spec["schedule"]["zone"])
    return revision({
        "version": VERSION, "id": prior.get("id") or str(uuid4()), "spec": spec,
        "owner": owner, "folder": folder, "enabled": True, "next": stamp, "pending": None,
        "runs": prior.get("runs", []), "unread": prior.get("unread", False),
        "previous": prior.get("previous", "") if same_input else "",
        "fingerprint": prior.get("fingerprint", "") if same_input else "",
        "seen": prior.get("seen", []) if same_input else [],
        "deferred": prior.get("deferred", []) if same_input else [],
        "outputs": prior.get("outputs", []) if same_input else [],
        "day": day, "count": prior.get("count", 0) if day == prior.get("day") else 0,
        "location": local_signature(now), "failures": 0,
    })


def validated(job):
    if (not isinstance(job, dict) or job.get("version") != VERSION or len(job.get("runs", [])) > HISTORY
            or specification(job.get("spec")) != job.get("spec")):
        raise Invalid("invalid")
    for key in ("id", "revision"):
        if str(UUID(job[key])) != job[key]:
            raise Invalid("invalid")
    deferred = job.get("deferred", [])
    if (not isinstance(deferred, list) or len(deferred) > MAX_ITEMS
            or any(not isinstance(ref, str) or len(ref) != 64
                   or any(c not in "0123456789abcdef" for c in ref) for ref in deferred)):
        raise Invalid("invalid")
    return deepcopy(job)


def close_run(job, state, now, *, result="", code="", signal=False, path="", more=False):
    pending = job["pending"]
    if not pending:
        raise Invalid("stale")
    record = dict(pending, state=state, end=now, text=clip(result, MAX_OUTPUT), code=code,
                  file=path, more=more, alert=bool(signal))
    job["pending"] = None
    job["runs"] = [record, *job["runs"][:HISTORY-1]]
    job["unread"] |= bool(signal)
    if not job["next"]:
        job["enabled"] = False
    return {"job": revision(job), "signal": bool(signal)}


def failed(job, now, code, *, uncertain=False, pause=True, result="", path=""):
    job["failures"] += 1
    if pause or uncertain or job["failures"] >= 3:
        job["enabled"], job["next"] = False, None
    return close_run(job, "unknown" if uncertain else "failed", now, code=code, result=result, path=path,
                     signal=job["failures"] == 1 or not job["enabled"])


def claim(job, now, manual):
    if job["pending"]:
        raise Invalid("busy")
    spec = job["spec"]
    rule = spec["schedule"]
    due = job["next"]
    if not manual and (not job["enabled"] or not due or due > now):
        raise Invalid("early")
    # Manual runs are independent of the interval anchor. A run that coincides
    # with an already-due slot consumes that slot instead of dispatching twice.
    if due and (due <= now or rule["kind"] == "once"):
        job["next"] = next_slot(rule, max(now, due), previous=due)
    job["pending"] = {"id": str(uuid4()), "time": now, "slot": now if manual else due, "manual": manual,
                      "state": "checking", "charged": False, "model": spec["model"], "provider": spec["provider"]}
    job["location"] = local_signature(now)
    if not manual and now - due > 90 and not spec["catch_up"]:
        return close_run(job, "missed", now)
    return {"job": revision(job)}


def reserve(job, sample, now):
    """Preflight cannot consume budget. Charge one slot before a possibly paid dispatch."""
    spec, pending = job["spec"], job["pending"]
    if not pending or pending["state"] != "checking":
        raise Invalid("stale")
    if sample.empty or (sample.fingerprint and not sample.seen and spec["economy"]
                        and job["fingerprint"] == sample.fingerprint and not pending["manual"]):
        job["failures"] = 0
        if sample.empty:
            job["deferred"] = []
        return close_run(job, "same", now)
    if spec["provider"] != "none":
        day = day_key(now, spec["schedule"]["zone"])
        if day != job["day"]:
            job["day"], job["count"] = day, 0
        if job["count"] >= spec["limit"]:
            return close_run(job, "budget", now)
        job["count"] += 1
        pending["charged"] = True
    pending["state"] = "working"
    return {"job": revision(job)}


def complete(job, sample, answer, now, *, quiet=False, path=""):
    spec = job["spec"]
    if not job["pending"] or job["pending"]["state"] != "working":
        raise Invalid("stale")
    # Only the journal is durable for a raw read. A verified report contains
    # the entire batch, and a model consumes the entire input before summarizing.
    if spec["provider"] == "none" and not path and sample.ends:
        sample = sample.fit_history(MAX_OUTPUT, job["seen"])
        answer = sample.text.strip()
    job["failures"] = 0
    job["seen"] = list(sample.seen)
    job["deferred"] = list(sample.deferred) if spec["source"] == "freelancehunt" else []
    job["fingerprint"] = sample.fingerprint
    if quiet:
        return close_run(job, "quiet", now, more=sample.more)
    ref = digest(" ".join(answer.split()).casefold())
    duplicate = ref in job["outputs"]
    job["outputs"] = [ref, *[x for x in job["outputs"] if x != ref][:19]]
    job["previous"] = clip(answer, 3000)
    alert = spec["notify"] == "always" or (
        spec["notify"] == "changes" and (not duplicate or spec["provider"] == spec["source"] == "none"))
    return close_run(job, "success", now, result=answer, signal=alert, path=path, more=sample.more)


def control(job, command, now):
    if command in {"recover", "stop"}:
        if not job["pending"]:
            raise Invalid("stale")
        attempted = job["pending"]["state"] == "working"
        job["enabled"], job["next"] = False, None
        return close_run(job, "unknown" if attempted else "stopped", now, code=command, signal=command == "recover")
    if job["pending"]:
        raise Invalid("busy")
    if command == "pause":
        job["enabled"], job["next"] = False, None
    elif command == "resume":
        job["next"] = next_slot(job["spec"]["schedule"], now)
        if not job["next"]:
            raise Invalid("past")
        job["enabled"] = True
        job["failures"] = 0
        job["location"] = local_signature(now)
    elif command == "ack":
        job["unread"] = False
    elif command == "travel":
        if job["enabled"]:
            job["next"] = recalculate(job["spec"]["schedule"], job["next"], now)
            job["location"] = local_signature(now)
    else:
        raise Invalid("command")
    return {"job": revision(job)}
