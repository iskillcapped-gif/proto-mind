"""Per-chat generation receipts and verified assets. Never store tokens or signed URLs."""

from __future__ import annotations

import hashlib
import json
import math
import os
import stat
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from proto_mind import studio_catalog as catalog
from proto_mind import studio_render as render
from proto_mind import studio_services as services
from proto_mind.native_public_web import public_stream
from proto_mind.studio_login import OAUTH, access, login, renewed

ROOT = "studio-v1"


def _write(path, row):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, prefix=".save-"
    ) as f:
        temp = Path(f.name)
        try:
            f.write(
                json.dumps(
                    row, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                ).encode()
            )
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 600_000:
        raise ValueError("Studio record unavailable.")
    return json.loads(path.read_bytes())


def _sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _fingerprint(row):
    return hashlib.sha256(
        json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@contextmanager
def _lease(folder):
    """One writer per chat. OS releases on process death, journal survives."""
    file = folder / ".studio.lock"
    if file.is_symlink():
        raise ValueError("Unsafe studio lock.")
    with file.open("a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("This studio is already working.") from None
        yield


def _history(folder, prefix, n):
    """Read each receipt independently. Never repair or remove files on open."""
    out, skipped, candidates = [], 0, []
    if folder.is_dir():
        for path in folder.glob(prefix + "-*.json"):
            try:
                candidates.append((path.lstat().st_mtime_ns, path))
            except OSError:
                skipped += 1
        for _, path in sorted(candidates, reverse=True):
            try:
                item = _read(path)
                if (not isinstance(item, dict) or
                        path.name != f"{prefix}-{catalog.exact_id(item['id'])}.json" or
                        not math.isfinite(item["created"])):
                    raise ValueError("Invalid receipt")
                if prefix == "job":
                    _prepare_history_job(item)
                elif (item["kind"] not in ("audio", "image", "video") or not isinstance(item["name"], str)
                      or not isinstance(item["ext"], str) or type(item["size"]) is not int
                      or not math.isfinite(item["duration"])):
                    raise ValueError("Invalid asset")
                # A corrupt number or surrogate must not poison the whole response.
                json.dumps(item, ensure_ascii=False, allow_nan=False).encode()
                out.append(item)
            except (ValueError, AttributeError, OSError, TypeError, KeyError, OverflowError, RecursionError):
                skipped += 1
                continue
            if len(out) >= n:
                break
    return out, skipped


def _prepare_history_job(job):
    tracks, steps = job["plan"]["items"], job["steps"]
    if (not isinstance(tracks, list) or not isinstance(steps, list)
            or not 1 <= len(tracks) == len(steps) <= catalog.MAX_ITEMS
            or not isinstance(job["status"], str)):
        raise ValueError("Incomplete Studio receipt")
    routes = set()
    missing = False
    for track, step in zip(tracks, steps, strict=True):
        if not isinstance(step, dict) or track["kind"] not in catalog.KINDS or not isinstance(step["status"], str):
            raise ValueError("Incomplete Studio step")
        if step.get("asset"):
            catalog.exact_id(step["asset"])
        elif step.get("remote") and step["status"] != "failed":
            model = catalog.MODELS.get(track.get("model"))
            if model is None:
                missing = True
            else:
                routes.add(model["route"])
    # Completed clips from a removed provider are still usable locally.
    job["resume_routes"] = sorted(routes)
    if missing:
        job["unavailable_model"] = True


def _review(plan, assets, ru):
    routes = sorted(
        {
            catalog.MODELS[t["model"]]["route"]
            for t in plan["items"]
            if not t.get("asset")
        }
    )
    cost = 0.0
    credits = 0
    lines = []
    for i, t in enumerate(plan["items"], 1):
        if t.get("asset"):
            lines.append(
                f"{i}. "
                + ("Локально · " if ru else "Local · ")
                + assets[t["asset"]]["name"][:80]
            )
            continue
        model = catalog.MODELS[t["model"]]
        price = catalog.estimate(t)
        cost += price["value"] or 0
        credits += int(price["unit"] == "credits")
        if t.get("reference"):
            lines.append(
                ("Изображение → " if ru else "Image → ")
                + catalog.PROVIDERS[model["route"]]
                + " · "
                + assets[t["reference"]]["name"][:80]
            )
        if t["model"] == catalog.AVATAR_MODEL:
            voice = t.get("voice") or ("голос аватара" if ru else "avatar voice")
            if t.get("narration"):
                detail = (
                    ("Аудиофайл" if ru else "Audio file")
                    + " → Runway · "
                    + assets[t["narration"]]["name"][:80]
                )
            else:
                detail = (
                    ("Голос" if ru else "Voice")
                    + " · "
                    + voice
                    + " · "
                    + " ".join(t["prompt"].split())[:84]
                )
            lines.append(f"{i}. Runway · GWM-1 Avatars · {t['avatar']}\n{detail}")
            continue
        if t.get("title"):
            lines.append(
                ("Название · " if ru else "Title · ") + " ".join(t["title"].split())
            )
        if t.get("lyrics"):
            lines.append(
                ("Текст песни → " if ru else "Lyrics → ")
                + catalog.PROVIDERS[model["route"]]
                + " · "
                + str(len(t["lyrics"]))
                + (" зн." if ru else " chars")
            )
        lines.append(
            f"{i}. {catalog.PROVIDERS[model['route']]} · {model['label']}"
            + (f" · {t['duration']} s" if t["duration"] else "")
            + " · "
            + " ".join(t["prompt"].split())[:84]
        )
    totals = []
    if cost:
        totals.append("≈ $" + format(cost, ".2f"))
    if credits:
        totals.append(
            f"Запросов по тарифу сервиса · {credits}"
            if ru
            else f"Requests at provider rates · {credits}"
        )
    if not routes:
        totals.append("Локально" if ru else "Local")
    return {
        "routes": routes,
        "cost": round(cost, 3) if not cost.is_integer() else int(cost),
        "credits": credits,
        "review": " + ".join(totals) + "\n\n" + "\n".join(lines),
    }


class Studio:
    def __init__(self, state_dir, chat, *, emit=lambda _: None, stop=None):
        self.chat = catalog.exact_id(chat)
        self.state_dir = Path(state_dir).resolve()
        self.folder = self.state_dir / ROOT / self.chat
        self.stop = stop or threading.Event()
        self.emit = emit
        self._safe()

    def _safe(self):
        if (
            self.folder.parent.is_symlink()
            or self.folder.is_symlink()
            or self.folder.resolve() != self.folder
        ):
            raise ValueError("Invalid Studio location.")

    def _prepare(self):
        self._safe()
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._safe()

    def _temp(self):
        return self.folder / (".part-" + str(uuid4()))

    def state(self):
        jobs, unavailable_jobs = _history(self.folder, "job", 16)
        assets, unavailable_assets = _history(self.folder, "asset", 120)
        return {"jobs": jobs, "assets": assets, "unavailable_records": unavailable_jobs + unavailable_assets}

    def _job_path(self, identifier):
        return self.folder / ("job-" + catalog.exact_id(identifier) + ".json")

    def _save(self, job, phase=None):
        if phase:
            job["status"] = phase
        job["updated"] = time.time()
        _write(self._job_path(job["id"]), job)
        self.emit({"job": job})

    def _check(self):
        if self.stop.is_set():
            raise InterruptedError("Stopped.")

    def _store(self, path, title, expected=None, *, voiced=False):
        meta = render.inspect(path)
        if expected and meta["kind"] != ("video" if expected == "video" else "audio"):
            raise ValueError("The result does not match the requested media type.")
        if voiced:
            with render._open(path) as source:
                if not meta["audio"] or next(source.decode(audio=0), None) is None:
                    raise services.Uncertain(
                        "No decodable avatar audio. Check the original video in Runway."
                    )
        key = str(uuid4())
        name = " ".join(str(title).split())[:100] or "Proto-Mind"
        row = {
            **meta,
            "id": key,
            "name": name,
            "created": time.time(),
            "sha": _sha(path),
        }
        dest = self.folder / (key + "." + meta["ext"])
        if dest.exists():
            raise ValueError("Unexpected media name collision.")
        if os.name != "nt":
            path.chmod(0o600)
        path.rename(dest)
        _write(self.folder / ("asset-" + key + ".json"), row)
        return row

    def resolve(self, key):
        key = catalog.exact_id(key)
        row = _read(self.folder / ("asset-" + key + ".json"))
        if row["id"] != key or row["ext"] not in {
            "png",
            "jpg",
            "mp3",
            "mp4",
            "webm",
            "wav",
            "m4a",
        }:
            raise ValueError("Invalid media record.")
        path = self.folder / (key + "." + row["ext"])
        if (
            path.is_symlink()
            or not path.is_file()
            or path.resolve() != path
            or path.stat().st_size != row["size"]
            or _sha(path) != row["sha"]
        ):
            raise ValueError("Media changed or was moved. Choose the file again.")
        return path, row

    def import_file(self, path):
        """Native file picker only. Never accept a path from model output or the editor."""
        if (
            not isinstance(path, str)
            or len(path) > 4096
            or not Path(path).is_absolute()
        ):
            raise ValueError("Choose a local media file.")
        source = Path(path)
        if (
            source.is_symlink()
            or source.resolve().is_relative_to(self.state_dir)
            or (
                os.name == "nt" and (path.startswith(("\\\\", "//")) or ":" in path[2:])
            )
            or source.suffix.lower()
            not in {
                ".png",
                ".jpg",
                ".jpeg",
                ".mp4",
                ".mov",
                ".webm",
                ".m4v",
                ".m4a",
                ".mp3",
                ".wav",
            }
        ):
            raise ValueError("Choose a regular media file outside private app storage.")
        self._prepare()
        with _lease(self.folder):
            temp = self._temp()
            try:
                initial = source.stat()
                if (
                    not stat.S_ISREG(initial.st_mode)
                    or not 0 < initial.st_size <= render.MAX_ASSET
                ):
                    raise ValueError("Choose a regular file up to 512 MiB.")
                with source.open("rb") as f, temp.open("xb") as out:
                    if not os.path.samestat(initial, os.fstat(f.fileno())):
                        raise ValueError("Source changed.")
                    for part in iter(lambda: f.read(1024 * 1024), b""):
                        self._check()
                        if out.tell() + len(part) > initial.st_size:
                            raise ValueError("File changed during import.")
                        out.write(part)
                    if (
                        initial.st_mtime_ns != os.fstat(f.fileno()).st_mtime_ns
                        or out.tell() != initial.st_size
                    ):
                        raise ValueError("File changed during import.")
                return self._store(temp, source.name)
            finally:
                temp.unlink(missing_ok=True)

    def _assets(self, plan):
        refs = {}
        video_seconds = 0
        for item in plan["items"]:
            if item.get("asset"):
                asset = self.resolve(item["asset"])[1]
                if asset["kind"] != ("video" if item["kind"] == "video" else "audio"):
                    raise ValueError("This media track has the wrong type.")
                refs[asset["id"]] = asset
                length = min(item["duration"] or asset["duration"], asset["duration"])
                if length > 300.5:
                    raise ValueError("Trim the track to five minutes.")
            else:
                length = item["duration"]
                if item.get("narration"):
                    ref = self.resolve(item["narration"])[1]
                    mime = catalog.AVATAR_AUDIO.get(ref["ext"])
                    if ref["kind"] != "audio" or not mime:
                        raise ValueError("Avatar audio must be an MP3, WAV or M4A.")
                    if (
                        4 * ((ref["size"] + 2) // 3) + len(mime) + 13
                        > catalog.MAX_AVATAR_WIRE
                    ):
                        raise ValueError("Choose a shorter recording for the avatar.")
                    length = ref["duration"]
                    refs[ref["id"]] = ref
                if item.get("reference"):
                    ref = self.resolve(item["reference"])[1]
                    if ref["kind"] != "image":
                        raise ValueError("Choose a still image as reference.")
                    refs[ref["id"]] = ref
            if item["kind"] == "video":
                video_seconds += length
        if video_seconds > 180.5:
            raise ValueError("Trim the timeline to 3 minutes.")
        known_duration = not any(
            t.get("model") == catalog.AVATAR_MODEL and not t.get("narration")
            for t in plan["items"]
        )
        if (
            known_duration
            and video_seconds
            and any(
                t["offset"] >= video_seconds
                for t in plan["items"]
                if t["kind"] != "video"
            )
        ):
            raise ValueError("A soundtrack starts after the video ends.")
        if all(t["kind"] != "video" for t in plan["items"]):
            if not any(t["level"] for t in plan["items"]):
                raise ValueError("All tracks are muted.")
            for t in plan["items"]:
                duration = t["duration"]
                if t.get("asset"):
                    length = refs[t["asset"]]["duration"]
                    duration = min(duration or length, length)
                if t["offset"] + duration > 300.5:
                    raise ValueError("Trim the audio mix to five minutes.")
        return refs

    def quote(self, plan, ru=False):
        """Stateless preview. The desktop confirms this exact quote outside web content."""
        plan = catalog.validate_plan(plan)
        refs = self._assets(plan)
        row = {
            "id": str(uuid4()),
            "chat": self.chat,
            "plan": plan,
            "created": int(time.time()),
            "inputs": {key: item["sha"] for key, item in refs.items()},
            **_review(plan, refs, ru),
        }
        return {**row, "proof": _fingerprint(row)}

    def run(self, quote, secrets):
        self._prepare()
        with _lease(self.folder):
            body = {k: v for k, v in quote.items() if k != "proof"}
            if (
                body["chat"] != self.chat
                or _fingerprint(body) != quote.get("proof")
                or not 0 <= time.time() - body["created"] < 1800
            ):
                raise ValueError(
                    "The studio quote changed or expired. Review it again."
                )
            plan = catalog.validate_plan(body["plan"])
            refs = self._assets(plan)
            if (
                plan != body["plan"]
                or {k: v["sha"] for k, v in refs.items()} != body["inputs"]
                or _review(plan, refs, False)["routes"] != body["routes"]
            ):
                raise ValueError("The media inputs changed. Review the project again.")
            if self._job_path(body["id"]).exists():
                raise ValueError(
                    "This request was already recorded. Never submit it twice."
                )
            for route in body["routes"]:
                access(route, secrets.get(route))
            job = {
                k: body[k]
                for k in ("id", "created", "plan", "routes", "cost", "credits")
            }
            job.update(
                steps=[
                    {"status": "ready", "asset": item["asset"]}
                    if item.get("asset")
                    else {"status": "waiting"}
                    for item in plan["items"]
                ]
            )
            self._check()
            self._save(job, "queued")
            return self._advance(job, secrets, submit=True)

    def recover(self, key, secrets):
        with _lease(self.folder):
            job = _read(self._job_path(key))
            if job["id"] != key or job["status"] == "ready":
                raise ValueError("Check the existing result.")
            check = dict(job)
            _prepare_history_job(check)
            if check.get("unavailable_model"):
                raise ValueError("This model is no longer available. Check the provider library.")
            return self._advance(job, secrets, submit=False)

    def _result(self, outcome, kind, title, *, voiced=False):
        temp = self._temp()
        try:
            with temp.open("xb") as f:
                if "bytes" in outcome:
                    f.write(outcome["bytes"])
                else:
                    with public_stream(
                        outcome["url"],
                        secure=True,
                        limit=render.MAX_ASSET,
                        seconds=240,
                        cancelled=self.stop,
                    ) as (_, _, chunks):
                        for data in chunks:
                            f.write(data)
                f.flush()
                os.fsync(f.fileno())
            return self._store(temp, title, kind, voiced=voiced)
        finally:
            temp.unlink(missing_ok=True)

    def _advance(self, job, secrets, *, submit):
        plan = job["plan"]
        job.pop("error", None)
        current = None
        try:
            for i, (track, step) in enumerate(zip(plan["items"], job["steps"])):
                current = step
                if step.get("asset"):
                    continue
                remote = step.get("remote")
                if not submit and (not remote or step["status"] == "failed"):
                    continue
                route = catalog.MODELS[track["model"]]["route"]
                credential = secrets.get(route)
                access(route, credential)
                self._check()
                if submit:
                    reference = None
                    media = track.get("reference") or track.get("narration")
                    if media:
                        path, info = self.resolve(media)
                        mime = (
                            catalog.AVATAR_AUDIO[info["ext"]]
                            if track.get("narration")
                            else info["mime"]
                        )
                        reference = (mime, path.read_bytes())
                        if hashlib.sha256(reference[1]).hexdigest() != info["sha"]:
                            raise ValueError("Reference changed.")
                    step["status"] = "sending"
                    self._save(job, "generating")
                    self._check()
                    outcome = services.create(
                        track, plan["ratio"], credential, reference, stop=self.stop
                    )
                else:
                    outcome = services.lookup(track, credential, remote, stop=self.stop)
                deadline = time.monotonic() + 720
                while True:
                    if outcome.get("remote"):
                        step["remote"] = outcome["remote"]
                    if outcome.get("library"):
                        step["library"] = outcome["library"]
                    if outcome.get("url") or outcome.get("bytes"):
                        step["status"] = "downloading"
                        self._save(job, "downloading")
                        title = track.get("title") or (
                            catalog.MODELS[track["model"]]["label"] + " · " + str(i + 1)
                        )
                        asset = self._result(
                            outcome,
                            track["kind"],
                            title,
                            voiced=track["model"] == catalog.AVATAR_MODEL,
                        )
                        step.update(asset=asset["id"], status="ready")
                        self._save(job)
                        break
                    if not step.get("remote"):
                        step["status"] = "library" if step.get("library") else "review"
                        self._save(job, step["status"])
                        return job
                    step["status"] = "pending"
                    self._save(job, "pending")
                    if not submit or time.monotonic() > deadline:
                        return job
                    interval = 12 if route in {"eleven", "suno", "runway_mcp"} else 6
                    if self.stop.wait(interval):
                        raise InterruptedError()
                    outcome = services.lookup(
                        track, credential, step["remote"], stop=self.stop
                    )
            current = None
            if not all(s.get("asset") for s in job["steps"]):
                self._save(job, "review")
            else:
                self._check()
                self._finish(job)
        except InterruptedError:
            self._save(job, "stopped")
        except services.Refused as exc:
            if current is not None:
                current["status"] = "failed" if not current.get("remote") else "review"
            job["error"] = str(exc)[:250]
            self._save(job, "review")
        except Exception as exc:
            if self.stop.is_set():
                if current is not None:
                    current["status"] = "pending" if current.get("remote") else "review"
                self._save(job, "stopped")
                return job
            if current is not None:
                current["status"] = "review"
            # No remote body, key, signed URL, stack trace or prompt in an error or receipt.
            job["error"] = (
                str(exc)[:250]
                if isinstance(exc, services.Uncertain)
                else "Local export failed. Keep the completed clips."
                if current is None
                else "Check the provider library before creating another version."
            )
            self._save(job, "review")
        return job

    def _finish(self, job):
        tracks = job["plan"]["items"]
        parts = [
            (track, *self.resolve(step["asset"]))
            for track, step in zip(tracks, job["steps"])
        ]
        if (
            len(parts) == 1
            and not tracks[0]["offset"]
            and not tracks[0].get("asset")
            and not job["plan"].get("mix")
        ):
            job["output"] = job["steps"][0]["asset"]
        else:
            temp = self._temp()
            try:
                self._save(job, "editing")

                def progress(i, total):
                    self.emit({"progress": round(100 * i / total), "id": job["id"]})

                render.assemble(
                    parts,
                    temp,
                    job["plan"]["ratio"],
                    cancelled=self.stop.is_set,
                    progress=progress,
                )
                job["output"] = self._store(temp, "Proto-Mind · " + job["id"][:8])["id"]
            finally:
                temp.unlink(missing_ok=True)
        self._save(job, "ready")


def dispatch(backend, params, emit, request_id):
    """Private desktop RPC. Untrusted chat HTML and agent tools have no access to this method."""
    stop = backend.closing
    if stop.is_set():
        raise ValueError("This studio has closed.")
    op = params.get("op")
    route = params.get("route")
    if op in ("login", "renew", "voices", "account_check"):
        if route not in catalog.PROVIDERS:
            raise ValueError("Unknown media provider.")
        if op == "login":
            return {"credential": login(route, cancelled=stop)}
        credential = params.get("credential", "")
        if op == "renew":
            return {"credential": renewed(route, credential)}
        if op == "voices" and route == "eleven":
            return {"voices": services.voices(credential)}
        if op == "account_check" and route in OAUTH:
            from proto_mind.studio_mcp import invoke

            item = {"prompt": "Example", "duration": 5, "instrumental": True}
            name = invoke(route, access(route, credential), item, "16:9", check=True)
            return {"tool": name}
        raise ValueError("Unsupported provider action.")
    preferences = backend.state_dir / "studio-defaults.json"
    if op == "defaults":
        prefs = catalog.normalize_defaults(params["defaults"])
        _write(preferences, prefs)
        return {"defaults": prefs}
    defaults = catalog.normalize_defaults(
        _read(preferences) if preferences.exists() else {}
    )
    info = {
        "models": list(catalog.MODELS.values()),
        "routes": catalog.PROVIDERS,
        "defaults": defaults,
        "voice": catalog.DEFAULT_VOICE,
    }
    if op == "catalog":
        return info

    def progress(data):
        emit({"event": "studio_progress", "request_id": request_id, **data})

    studio = Studio(backend.state_dir, params["chat"], emit=progress, stop=stop)
    if op == "state":
        result = {**info, **studio.state()}
        if params.get("assistant"):
            result["draft"] = catalog.draft_from_text(params["assistant"], defaults)
        return result
    if op == "quote":
        return studio.quote(params["plan"], params.get("ru") is True)
    if op == "import":
        return studio.import_file(params["path"])
    if op == "previews":
        ids = params["ids"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 4:
            raise ValueError("Invalid preview selection.")
        result = {}
        for identifier in dict.fromkeys(catalog.exact_id(key) for key in ids):
            studio._check()
            try:
                path, row = studio.resolve(identifier)
                result[identifier] = render.thumbnail(path, row)
            except (
                OSError,
                ValueError,
                RuntimeError,
                KeyError,
                IndexError,
                StopIteration,
            ):
                # A moved file or unsupported decoder cannot block the other previews.
                result[identifier] = {}
        return result
    if op == "resolve":
        path, row = studio.resolve(params["id"])
        return {"path": str(path), "asset": row}
    if op == "run":
        return studio.run(params["quote"], params["secrets"])
    if op == "recover":
        return studio.recover(params["id"], params["secrets"])
    raise ValueError("Unknown studio action.")
