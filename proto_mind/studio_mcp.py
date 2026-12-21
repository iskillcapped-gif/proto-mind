"""Narrow adapter to the authenticated catalog on the official Runway and Suno servers."""

from __future__ import annotations

import http.client
import json
import re
from urllib.parse import urlsplit

from proto_mind.native_mcp import MCPClient
from proto_mind.studio_catalog import music_prompt
from proto_mind.studio_login import OAUTH
from proto_mind.studio_services import Refused, Uncertain, interruptible, remote_id


def _compact(name):
    return re.sub("[^a-z0-9]", "", name.lower())


def _tools(client):
    cursor = None
    for _ in range(5):
        result = client.request("tools/list", {"cursor": cursor} if cursor else {})
        for entry in result.get("tools", [])[:200]:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                yield entry
        cursor = result.get("nextCursor")
        if not cursor:
            break


def _accepted(prop, value):
    if not isinstance(prop, dict):
        return False
    types = prop.get("type", [])
    if isinstance(types, str):
        types = [types]
    if not isinstance(types, list):
        return False
    if isinstance(prop.get("enum"), list) and value not in prop["enum"]:
        return False
    if isinstance(value, str):
        lo, hi = prop.get("minLength", 0), prop.get("maxLength", 50000)
        return (
            type(lo) is int
            and type(hi) is int
            and lo <= len(value) <= hi
            and (not types or "string" in types)
        )
    if type(value) is bool:
        return not types or "boolean" in types
    if type(value) is int:
        lo, hi = prop.get("minimum", value), prop.get("maximum", value)
        return (
            type(lo) in (int, float)
            and type(hi) in (int, float)
            and lo <= value <= hi
            and (not types or "integer" in types or "number" in types)
        )
    return isinstance(value, list) and "array" in types


def select(tools, route, item, ratio, identifier=None):
    """Require a recognized *live* schema. Never guess additional mutating tool calls."""
    music = route == "suno"
    names = (
        [
            "makesong",
            "createsong",
            "generatesong",
            "generatemusic",
            "makemusic",
            "createmusic",
            "makesongs",
            "createsongs",
            "generatesongs",
            "generateclips",
            "createclips",
            "generate",
        ]
        if music
        else [
            "generatevideo",
            "createvideo",
            "texttovideo",
            "generatevideos",
            "generatefromtext",
        ]
    )
    if identifier:
        names = (
            [
                "getsong",
                "getsongs",
                "getclip",
                "getclips",
                "getmusic",
                "getgeneration",
                "getgenerationstatus",
                "getsongstatus",
                "gettask",
                "getstatus",
                "getjob",
                "getjobstatus",
            ]
            if music
            else [
                "getgeneration",
                "getgenerationstatus",
                "gettask",
                "gettaskstatus",
                "getvideo",
                "getstatus",
                "getjob",
            ]
        )
    matched = []
    for entry in tools:
        name = _compact(entry["name"]).removeprefix("suno").removeprefix("runway")
        if name in names:
            matched.append((names.index(name), entry))
    for _, row in sorted(matched, key=lambda pair: pair[0]):
        schema = row.get("inputSchema") or {}
        if not isinstance(schema, dict):
            continue
        fields = schema.get("properties", {})
        required = schema.get("required", [])
        if (
            not isinstance(fields, dict)
            or not all(isinstance(p, dict) for p in fields.values())
            or not isinstance(required, list)
            or not all(isinstance(k, str) for k in required)
        ):
            continue
        values = {}
        if identifier:
            for key in fields:
                low = _compact(key)
                if low in {
                    "id",
                    "songid",
                    "clipid",
                    "jobid",
                    "generationid",
                    "taskid",
                    "videoid",
                    "requestid",
                }:
                    values[key] = identifier
                    break
                if low in {"ids", "songids", "clipids", "generationids", "taskids"}:
                    values[key] = [identifier]
                    break
        else:
            prompt = item["prompt"]

            # Some Suno catalogs expose lyrics and style separately, others
            # accept a single description. Never silently discard a verse.
            def compatible(names, value, properties=fields):
                return next(
                    (
                        k
                        for k, spec in properties.items()
                        if _compact(k) in names and _accepted(spec, value)
                    ),
                    None,
                )

            lyrics = music and item.get("lyrics")
            lyric_key = compatible({"lyrics", "songlyrics"}, lyrics) if lyrics else None
            title = music and item.get("title")
            title_key = compatible({"title", "songtitle"}, title) if title else None
            styles = ("style", "styles", "musicstyle", "tags")
            # Only a schema explicitly advertising custom mode and a separate
            # style field can use prompt as the lyric field.
            custom_prompt = (
                lyrics
                and not lyric_key
                and not any(_compact(k) in {"lyrics", "songlyrics"} for k in fields)
                and compatible({"custommode"}, True)
                and compatible(styles, prompt)
                and compatible({"prompt"}, lyrics)
            )
            if custom_prompt:
                lyric_key = custom_prompt
            if music:
                text = dict(item)
                if lyric_key:
                    text.pop("lyrics", None)
                if title_key:
                    text.pop("title", None)
                prompt = music_prompt(text)
            aliases = (
                *(styles if lyric_key else ()),
                "description",
                "songdescription",
                "gptdescriptionprompt",
                "prompt",
                "prompttext",
                "textprompt",
                "userprompt",
                "text",
                "musicprompt",
                "songprompt",
                "videoprompt",
                "idea",
                "query",
            )
            aliases = sorted(
                aliases, key=lambda alias: alias not in {_compact(k) for k in required}
            )
            for alias in aliases:
                key = next(
                    (
                        k
                        for k in fields
                        if k != lyric_key
                        and _compact(k) == alias
                        and _accepted(fields[k], prompt)
                    ),
                    None,
                )
                if key:
                    values[key] = prompt
                    break
            if not values:
                continue
            extras = {
                "duration": item["duration"],
                "durationseconds": item["duration"],
                "seconds": item["duration"],
                "durationsecs": item["duration"],
                "aspectratio": ratio,
                "ratio": ratio,
                "count": 1,
                "numoutputs": 1,
                "numgenerations": 1,
            }
            if music:
                extras.update(
                    instrumental=item["instrumental"],
                    makeinstrumental=item["instrumental"],
                    isinstrumental=item["instrumental"],
                    custommode=bool(lyric_key),
                )
                if lyric_key:
                    values[lyric_key] = lyrics
                if title_key:
                    values[title_key] = title
                if item["instrumental"] and not any(
                    "instrumental" in _compact(k) for k in fields
                ):
                    values[key] = "Instrumental only. " + values[key]
            for field, prop in fields.items():
                alias = _compact(field)
                val = extras.get(alias)
                if val is not None and _accepted(prop, val):
                    values[field] = val
                if field in required and field not in values:
                    default = prop.get("default")
                    if (
                        default is not None
                        and alias
                        in {"model", "modelid", "version", "mode", "resolution"}
                        and _accepted(prop, default)
                    ):
                        values[field] = default
        if (
            values
            and set(required) <= values.keys()
            and all(_accepted(fields[k], v) for k, v in values.items())
        ):
            return row["name"], values
    raise Refused(
        "No compatible status tool. Check the provider library."
        if identifier
        else "No supported generation tool on this account. No paid call was sent."
    )


def extract(result, route, identifier=None):
    # Never send a full MCP result, remote descriptions, signed asset URLs or OAuth tokens to the chat.
    if result.get("isError"):
        raise Uncertain(
            "The media service reported an error. Check the account before repeating."
        )
    values, urls = {}, []

    def visit(value, depth=0):
        if depth > 10:
            return
        if isinstance(value, dict):
            for key, item in value.items():
                norm = _compact(key)
                if isinstance(item, str):
                    values.setdefault(norm, item)
                visit(item, depth + 1)
        elif isinstance(value, list):
            for item in value[:40]:
                visit(item, depth + 1)
        elif isinstance(value, str):
            if value.lstrip().startswith(("{", "[")):
                try:
                    visit(json.loads(value), depth + 1)
                    return
                except ValueError:
                    pass
            urls.extend(re.findall(r'https://[^\s<>"\]\)]+', value)[:10])

    visit(result.get("structuredContent") or {})
    visit(result.get("content") or [])
    remote = next(
        (
            values[k]
            for k in (
                "songid",
                "clipid",
                "taskid",
                "generationid",
                "jobid",
                "requestid",
                "videoid",
                "id",
            )
            if values.get(k)
        ),
        identifier,
    )
    state = values.get("status", "").lower()
    if state in {"failed", "cancelled", "canceled", "error", "rejected"}:
        raise Refused("The media service could not complete this generation.")
    output = {}
    for url in urls:
        parts = urlsplit(url)
        if route == "suno" and parts.hostname in {"suno.com", "www.suno.com"}:
            match = re.fullmatch(r"/(song|s)/([\w-]{4,120})/?", parts.path, re.ASCII)
            if match:
                output.setdefault("library", "https://suno.com" + parts.path)
                if match[1] == "song":
                    remote = remote or match[2]
        if parts.path.lower().endswith(
            (".mp3", ".wav", ".mp4", ".m4a", ".webm", ".mov")
        ):
            output.setdefault("url", url)
    for key in (
        "audiourl",
        "videourl",
        "downloadurl",
        "contenturl",
        "asseturl",
        "outputurl",
        "mp3url",
    ):
        if values.get(key, "").startswith("https://"):
            output["url"] = values[key]
            break
    if remote:
        try:
            output["remote"] = remote_id(remote)
        except Uncertain:
            if not output:
                raise
    if state in {
        "pending",
        "queued",
        "generating",
        "in_progress",
        "running",
        "submitted",
        "streaming",
    }:
        output.pop("url", None)
    if not output:
        raise Uncertain(
            "No media link or task ID. Inspect the provider library before trying again."
        )
    return output


def invoke(route, key, item, ratio, identifier=None, *, check=False, stop=None):
    configuration = dict(
        transport="http",
        endpoint=OAUTH[route]["resource"],
        command="",
        arguments=[],
        secret=key,
    )
    started = False
    try:
        client = MCPClient(configuration, timeout=240)
        with interruptible(stop, client.close), client:
            name, args = select(list(_tools(client)), route, item, ratio, identifier)
            if check:
                return name
            if stop is not None and stop.is_set():
                raise InterruptedError()
            started = True
            response = client.request("tools/call", {"name": name, "arguments": args})
            return extract(response, route, identifier)
    except (Refused, Uncertain):
        raise
    except (
        OSError,
        ValueError,
        AttributeError,
        TypeError,
        KeyError,
        http.client.HTTPException,
    ):
        if started:
            raise Uncertain(
                "Creator connection interrupted. Inspect your library. No retry."
            ) from None
        raise Refused(
            "Check the media account in settings. No generation request sent."
        ) from None
