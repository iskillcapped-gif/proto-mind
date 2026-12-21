"""Media Studio's shared catalog and strict editable draft format. No network or files."""

from __future__ import annotations

import json
import re
from uuid import UUID

KINDS = ("video", "speech", "music", "effect")
MAX_ITEMS = 12
DEFAULT_VOICE = "JBFqnCBsd6RMkjVDRZzb"
DEFAULTS = {"video": "omni", "music": "lyria", "speech": "multilingual", "effect": "fx"}
PROVIDERS = {
    "google": "Google Gemini API",
    "eleven": "ElevenLabs API",
    "runway": "Runway API",
    "runway_mcp": "Runway · MCP",
    "suno": "Suno · MCP",
}
MODELS = {}


def _model(
    key,
    label,
    route,
    kind,
    model,
    lo,
    hi,
    normal,
    *,
    reference=False,
    lengths=None,
    resolutions=None,
):
    MODELS[key] = {
        "id": key,
        "label": label,
        "route": route,
        "kind": kind,
        "model": model,
        "min": lo,
        "max": hi,
        "duration": normal,
        "reference": reference,
        "lengths": lengths or [],
        "resolutions": resolutions or (["720p"] if kind == "video" else []),
    }


_model(
    "omni",
    "Gemini Omni 1.2 Flash",
    "google",
    "video",
    "gemini-omni-1.2-flash",
    3,
    15,
    6,
    reference=True,
    resolutions=["720p", "1080p"],
)
_model("lyria", "Lyria 4", "google", "music", "lyria-4", 45, 300, 60)
_model(
    "seedance",
    "Seedance 2.5",
    "runway",
    "video",
    "seedance2_5",
    4,
    15,
    5,
    reference=True,
)
_model("gen45", "Gen-4.5", "runway", "video", "gen4.5", 2, 10, 5, reference=True)
_model("runway_auto", "Runway", "runway_mcp", "video", "", 4, 10, 5)
_model("suno_song", "Suno", "suno", "music", "", 15, 300, 60)
_model(
    "multilingual",
    "Eleven Multilingual v2",
    "eleven",
    "speech",
    "eleven_multilingual_v2",
    0,
    0,
    0,
)
_model("flash", "Eleven Flash v2.5", "eleven", "speech", "eleven_flash_v2_5", 0, 0, 0)
_model(
    "fx",
    "Eleven Sound Effects",
    "eleven",
    "effect",
    "eleven_text_to_sound_v2",
    1,
    30,
    3,
)
_model("eleven_music", "Eleven Music", "eleven", "music", "music_v1", 3, 300, 30)
_model(
    "veo",
    "Veo 3.1 Fast",
    "eleven",
    "video",
    "veo-3.1-fast-generate-001",
    4,
    8,
    6,
    lengths=[4, 6, 8],
    resolutions=["720p", "1080p"],
)
_model(
    "seedance_el",
    "Seedance 2.5",
    "eleven",
    "video",
    "bytedance-seedance-v2.5",
    4,
    15,
    5,
)

# Runway Avatar Videos generates the picture and synchronized voice together.
# Its duration follows the script/audio and the provider controls the native frame.
AVATAR_MODEL = "gwm_avatar"
AVATARS = (
    "influencer",
    "fashion-designer",
    "human-resource",
    "cooking-teacher",
    "tennis-coach",
    "music-superstar",
    "cat-character",
    "game-character",
    "game-character-man",
)
AVATAR_VOICES = tuple(
    [
        "victoria",
        "vincent",
        "clara",
        "drew",
        "skye",
        "max",
        "morgan",
        "felix",
        "mia",
        "marcus",
        "summer",
        "ruby",
        "aurora",
        "jasper",
        "leo",
        "adrian",
        "nina",
        "emma",
        "blake",
        "david",
        "maya",
        "nathan",
        "sam",
        "georgia",
        "petra",
        "adam",
        "zach",
        "violet",
        "roman",
        "luna",
    ]
)
AVATAR_AUDIO = {"mp3": "audio/mpeg", "wav": "audio/wav", "m4a": "audio/mp4"}
MAX_AVATAR_WIRE = 5 * 1024 * 1024
_model(
    AVATAR_MODEL, "Runway · GWM-1 Avatars", "runway", "video", "gwm1_avatars", 0, 0, 0
)
MODELS[AVATAR_MODEL].update(
    avatars=list(AVATARS), voices=list(AVATAR_VOICES), resolutions=[]
)


def _preset(value, allowed):
    if isinstance(value, str) and value in allowed:
        return value
    key = exact_id(value)
    if UUID(key).version != 4:
        raise ValueError("Choose a preset or an existing Runway ID.")
    return key


def music_prompt(item):
    parts = [item["prompt"]]
    if item.get("title"):
        parts.append("Title: " + item["title"])
    if item.get("lyrics"):
        parts.append("Sing these lyrics in their original language:\n" + item["lyrics"])
    return "\n\n".join(parts)


# Only a locally rendered, human-reviewed plan can reference a local asset. Assistant plans
# carry text and timings only. Provider IDs, paths, links, credentials and prices never come from AI.
DIRECTOR = """Create an editable media draft for Proto-Mind. Do not call providers or spend credits.
Give a one-sentence creative direction in the user's language, then one fenced pm-media JSON block.
Shape: {"ratio":"16:9","items":[{"kind":"video","prompt":"...","duration":6},{"kind":"speech","prompt":"Exact voiceover"},{"kind":"music","prompt":"...","duration":45,"instrumental":true},{"kind":"effect","prompt":"...","duration":2,"offset":1}]}.
Include ONLY requested kinds. At most 12 items. Video scenes play sequentially; audio tracks mix at
offset seconds (default 0). Ratio is 16:9 or 9:16. Video duration 3–15 seconds each, total up to 180s.
Write self-contained prompts and a consistent visual direction. Music length is a target. For speech
write the literal narration, no stage directions. Do not include API keys, local paths, URLs, model IDs,
or commentary inside the JSON. Do not claim media has been created. User brief follows.
"""


_BRIEF = re.compile(
    r"(?:^|[,\s])(?:сгенерируй|создай|придумай|сделай|подготовь|озвучь|generate|create|make|compose|produce)"
    r"\b[^\n.!?]{0,75}\b(?:видео(?:ролик)?|ролик|трейлер|музык[уа]|трек|песн[яю]|озвучк[уа]|джингл|звуковой эффект|"
    r"video|trailer|music|song|soundtrack|jingle|voiceover|voice-over|sound effect)\b",
    flags=re.IGNORECASE,
)


def direction_for(text):
    """A deliberate Studio brief is strict. Direct creative prompts keep the user's requested workflow."""
    if text.startswith(("🎬 Studio · ", "🎬 Студия · ")):
        return DIRECTOR
    if (
        len(text) <= 2400
        and _BRIEF.search(text)
        and not re.search(
            r"\b(?:ffmpeg|code|script|код|скрипт|сценарий|анализ|проанализируй|player|плеер|editor|редактор)\b",
            text,
            re.IGNORECASE,
        )
    ):
        return (
            "Only if the user is requesting new generated media and has not chosen another workflow, "
            "offer an editable Studio draft as follows. For all other tasks, ignore these directions.\n"
            + DIRECTOR
        )
    return ""


def exact_id(value):
    if not isinstance(value, str):
        raise ValueError("Invalid studio ID.")
    try:
        parsed = str(UUID(value))
    except ValueError:
        raise ValueError("Invalid studio ID.") from None
    if parsed != value.lower():
        raise ValueError("Invalid studio ID.")
    return parsed


def number(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid studio duration or level.")
    return value


def normalize_defaults(value):
    if not isinstance(value, dict) or not value.keys() <= set(KINDS):
        raise ValueError("Invalid media preferences.")
    result = dict(DEFAULTS, **value)
    if any(
        not isinstance(model, str)
        or model == AVATAR_MODEL
        or MODELS.get(model, {}).get("kind") != kind
        for kind, model in result.items()
    ):
        raise ValueError("Invalid model for this media type.")
    return result


def draft_from_text(text, defaults=None):
    if not isinstance(text, str) or len(text) > 600000:
        raise ValueError("Invalid studio draft.")
    block = re.search(
        r"(?:^|\n)[ \t]*\x60{3}pm-media[ \t]*\r?\n([\s\S]{1,48000}?)\r?\n[ \t]*\x60{3}(?:\s|$)",
        text,
        re.I,
    )
    if not block:
        raise ValueError("No pm-media draft.")
    try:
        return validate_plan(json.loads(block[1]), assistant=True, defaults=defaults)
    except (TypeError, ValueError, RecursionError, KeyError):
        raise ValueError(
            "Invalid media draft. Review the prompts before creating a new one."
        ) from None


def validate_plan(value, *, assistant=False, defaults=None):
    if (
        not isinstance(value, dict)
        or not value.keys()
        <= ({"ratio", "items"} if assistant else {"ratio", "items", "mix"})
        or type(value.get("mix", False)) is not bool
        or value.get("ratio", "16:9") not in ("16:9", "9:16")
    ):
        raise ValueError("Invalid studio aspect ratio.")
    items = value.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise ValueError("Choose 1–12 media tracks.")
    defaults = normalize_defaults(defaults or {})
    plan = {"ratio": value.get("ratio", "16:9"), "items": []}
    if value.get("mix"):
        plan["mix"] = True
    duration = 0
    for item in items:
        if not isinstance(item, dict) or item.get("kind") not in KINDS:
            raise ValueError("Invalid media type.")
        kind = item["kind"]
        fields = {"kind", "prompt", "duration", "offset", "instrumental"}
        if not assistant:
            fields |= {"model", "reference", "resolution", "asset", "level", "voice"}
            if kind == "video" and item.get("model") == AVATAR_MODEL:
                fields |= {"avatar", "narration"}
            if kind == "music":
                fields |= {"lyrics", "title"}
        if not item.keys() <= fields:
            raise ValueError("Unsupported studio field.")
        default = {"speech": 100, "music": 24, "effect": 68, "video": 70}[kind]
        track = {
            "kind": kind,
            "level": number(item.get("level", default), 0, 120),
            "offset": number(item.get("offset", 0), 0, 300),
        }
        if kind == "video" and track["offset"]:
            raise ValueError("Video scenes are sequential.")
        if item.get("asset"):
            if not item.keys() <= {"asset", "kind", "level", "offset", "duration"}:
                raise ValueError("An existing clip cannot also start a generation.")
            track.update(
                asset=exact_id(item["asset"]),
                duration=number(item.get("duration", 0), 0, 300),
            )
        else:
            key = item.get("model", defaults[kind])
            if not isinstance(key, str) or MODELS.get(key, {}).get("kind") != kind:
                raise ValueError("Unsupported media model.")
            model = MODELS[key]
            if key == AVATAR_MODEL:
                track["level"] = number(item.get("level", 100), 0, 120)
                if (
                    assistant
                    or "reference" in item
                    or "resolution" in item
                    or "instrumental" in item
                ):
                    raise ValueError("Review the avatar and voice separately.")
                track.update(
                    avatar=_preset(item.get("avatar", AVATARS[0]), AVATARS),
                    duration=number(item.get("duration", 0), 0, 0),
                    model=key,
                )
                if "narration" in item:
                    if "voice" in item or "prompt" in item:
                        raise ValueError(
                            "Select a voice recording or a script, not both."
                        )
                    track["narration"] = exact_id(item["narration"])
                    plan["items"].append(track)
                    continue
                if item.get("voice") not in (None, ""):
                    track["voice"] = _preset(item["voice"], AVATAR_VOICES)
            prompt = item.get("prompt")
            if (
                not isinstance(prompt, str)
                or not 1
                <= len(prompt.strip())
                <= (5000 if key == AVATAR_MODEL else 4500 if kind == "speech" else 1000)
                or any(ord(c) < 32 and c not in "\t\r\n" for c in prompt)
            ):
                raise ValueError("Check the length of each prompt.")
            d = item.get("duration", model["duration"])
            if assistant and type(d) is int:
                d = min(model["max"], max(model["min"], d))
                if model["lengths"]:
                    d = min(model["lengths"], key=lambda x: abs(x - d))
            d = number(d, model["min"], model["max"])
            if model["lengths"] and d not in model["lengths"]:
                raise ValueError("Unsupported clip length.")
            track.update(prompt=prompt.strip(), duration=d, model=key)
            if kind == "speech":
                voice = item.get("voice") or DEFAULT_VOICE
                if not isinstance(voice, str) or not re.fullmatch(
                    "[a-zA-Z0-9_-]{6,80}", voice
                ):
                    raise ValueError("Invalid ElevenLabs voice ID.")
                track["voice"] = voice
            if kind == "music":
                if type(item.get("instrumental", True)) is not bool:
                    raise ValueError("Invalid instrumental value.")
                track["instrumental"] = item.get("instrumental", True)
                for field, size in (("title", 100), ("lyrics", 3000)):
                    if field not in item:
                        continue
                    value = item[field]
                    if (
                        not isinstance(value, str)
                        or len(value) > size
                        or any(ord(c) < 32 and c not in "\n\r\t" for c in value)
                    ):
                        raise ValueError("Invalid song title or lyrics.")
                    if value.strip():
                        track[field] = value.strip()
                if track.get("lyrics") and track["instrumental"]:
                    raise ValueError("Turn on vocals before adding lyrics.")
                if key == "eleven_music" and len(music_prompt(track)) > 4100:
                    raise ValueError("Shorten the song description or lyrics.")
            if kind == "video" and key != AVATAR_MODEL:
                resolution = item.get("resolution", "720p")
                if resolution not in model["resolutions"]:
                    raise ValueError("Unsupported resolution.")
                track["resolution"] = resolution
                if item.get("reference"):
                    if not model["reference"]:
                        raise ValueError(
                            "Choose an image-to-video model for this reference."
                        )
                    track["reference"] = exact_id(item["reference"])
        if kind == "video":
            duration += track["duration"]
        plan["items"].append(track)
    if duration > 180:
        raise ValueError("The timeline exceeds three minutes.")
    return plan


def estimate(track):
    """Published standard output price only. Account credits and unknown prices stay explicit."""
    if track.get("asset"):
        return {"unit": "local", "value": 0}
    key, length = track["model"], track["duration"]
    if key == "lyria":
        return {"unit": "USD", "value": 0.10}
    if key == "omni":
        rate = 8688 if track["resolution"] == "1080p" else 5792
        return {"unit": "USD", "value": round(length * rate * 12 / 1_000_000, 3)}
    if key in ("gen45", "seedance"):
        return {
            "unit": "USD",
            "value": round((0.12 if key == "gen45" else 0.30) * length, 2),
        }
    return {"unit": "credits", "value": None}
