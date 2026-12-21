"""A local bilingual schedule draft. Parsing never creates a job or runs a command."""
from __future__ import annotations

import re
from datetime import date, timedelta

from proto_mind.automation_schedule import WEEKDAYS, civil, calendar_time

NUMBER = {
    "одну": 1, "один": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
    "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11, "двенадцать": 12,
    "пятнадцать": 15, "двадцать": 20, "тридцать": 30, "сорок": 40,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "fifteen": 15, "twenty": 20, "thirty": 30, "an": 1, "a": 1,
}
N = r"(\d{1,5}|" + "|".join(NUMBER) + ")"
UNIT = r"(мин(?:ут(?:у|ы)?)?|час(?:а|ов)?|сутки|день|дня|дней|min(?:ute)?s?|hours?|hrs?|days?)"
REPEAT = re.compile(r"\b(?:кажд(?:ый|ые|ую)|раз\s+в|every|each)\s+(?:" + N + r"\s+)?" + UNIT + r"\b")
DELAY = re.compile(r"\b(?:через|in|after)\s+(?:" + N + r"\s+)?" + UNIT + r"\b")
MORE_TIME = re.compile(r"(?:\s*,\s*|\s+)(?:(?:и|and)\s+)?" + N + r"\s+" + UNIT + r"\b")
DAILY = re.compile(r"\b(?:ежедневно|кажд(?:ый день|ое утро|ый вечер)|раз в день|по утрам|по вечерам|daily|(?:every|each) (?:day|morning|evening))\b")
DAYS = (r"понедельник(?:ам|и)?", r"вторник(?:ам|и)?", r"сред(?:у|ам|ы|а)", r"четверг(?:ам|и)?",
        r"пятниц(?:у|ам|ы|а)", r"суббот(?:у|ам|ы|а)", r"воскресень(?:е|ям|я)")
EN_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
BUSINESS = re.compile(r"\b(?:по будням|каждый (?:будний|рабочий) день|в (?:будние|рабочие) дни|weekdays?|(?:every|each) workday)\b")
WEEKEND = re.compile(r"\b(?:по выходным|каждые выходные|weekends?)\b")
WEEKLY = re.compile(r"\b(?:еженедельно|каждую неделю|раз в неделю|weekly|(?:every|each) week)\b")
EXPLICIT = re.compile(r"^(?:/auto(?:mate|mation|mations)?\b|/расписание\b|запланир(?:уй|овать)\b|создай автоматизацию\b|schedule\b|set up an automation\b)", re.I)
VERB = re.compile(
    r"\b(?:напомни(?:те)?|напоминай|провер(?:ь|яй)|следи|сообщ(?:и|ай)|пришли|присылай|собери|собирай|посмотри|"
    r"отслеживай|готовь|подготовь|составь|составляй|ищи|найди|сделай|делай|покажи|показывай|рассказывай|сравни(?:вай)?|сохраняй|"
    r"remind|check|watch|monitor|send|show|summari[zs]e|review|find|report|notify|track|compile|look|prepare|give)\b"
)
CLOCK = re.compile(r"\b(?:(?:в|к|at)\s+)?(\d{1,2}):(\d{2})\s*(am|pm|утра|дня|вечера|ночи)?\b"
                   r"|\b(?:в|к|at)\s+(\d{1,2})\s*(am|pm|утра|дня|вечера|ночи)?\b"
                   r"|\b(\d{1,2})\s*(am|pm)\b"
                   r"|\b(?:в|к|at)\s+(" + "|".join(k for k, v in NUMBER.items() if v <= 12 and k not in {"an", "a"})
                   + r")\s*(am|pm|утра|дня|вечера|ночи)?\b")


def _unit_minutes(unit):
    return 60 if unit.startswith(("час", "h")) else 1440 if unit.startswith(("д", "с", "d")) else 1


def _duration(value, match):
    """Consume consecutive units, largest first, without scanning the task body."""
    total, previous = 0, 1441
    while match:
        number, unit = match.groups()
        scale = _unit_minutes(unit)
        if scale >= previous:
            break
        count = int(number) if number and number.isdigit() else NUMBER.get(number, 1)
        total += count * scale
        previous = scale
        if scale == 60 and re.match(r"\s+(?:с половиной|and a half)\b", value[match.end():]):
            return total + 30
        match = MORE_TIME.match(value, match.end())
    return total


def parse(text: str, now: int):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 4000:
        return {}
    original = text.strip()
    value = original.lower().replace("ё", "е")
    lead = re.match(r"^(?:(?:брат(?:ик)?|пожалуйста|пм|proto[ -]?mind|please)[\s,!]+)+", value)
    offset = lead.end() if lead else 0
    value = value[offset:]
    explicit = EXPLICIT.match(value)
    if not explicit and (not VERB.search(value)
                         or re.search(r"\b(?:не|не надо|не нужно|don['’]t|do not|never)\s+" + VERB.pattern, value)
                         or value.startswith((
        "что ", "как ", "зачем ", "почему ", "если ", "explain ", "how ", "what ", "why ", "if ",
    )) or chr(96)*3 in value or len(value) > 1200 or "\n\n" in value):
        return {}
    zone = "Europe/Kyiv" if re.search(r"\b(?:по киеву|kyiv time)\b", value) else "UTC" if re.search(r"\butc\b", value) else "local"
    today = civil(now, zone).date()
    # Preserve weekday lists. Avoid treating ordinary words such as «в среде» as Wednesday.
    names = [rf"(?:{ru}|{en}s?)" for ru, en in zip(DAYS, EN_DAYS)]
    first_day = r"\b(?:(?:по|в|во|кажд(?:ую|ый|ое)|every|each|on)\s+(?:" + "|".join(names) + r")|" + "|".join(d+"s" for d in EN_DAYS) + r")\b"
    has_day = re.search(first_day, value)
    days = [i for i, pattern in enumerate(names) if re.search(rf"\b{pattern}\b", value)] if has_day else []
    clock = CLOCK.search(value)
    at = "18:00" if re.search("вечер|evening", value) else "09:00"
    if clock:
        h = int(clock[1] or clock[4] or clock[6] or NUMBER[clock[8]])
        suffix = clock[3] or clock[5] or clock[7] or clock[9]
        if h >= 24 or int(clock[2] or 0) >= 60 or (suffix in {"am", "pm"} and not 1 <= h <= 12):
            return {}
        if suffix in {"pm", "вечера", "дня"} and h < 12:
            h += 12
        if suffix in {"am", "ночи", "утра"} and h == 12:
            h = 0
        at = f"{h:02d}:{clock[2] or '00'}"
    weekly, daily, repeated, delay = WEEKLY.search(value), DAILY.search(value), REPEAT.search(value), DELAY.search(value)
    half_hour = re.search(r"\b(?:через полчаса|(?:in|after) half (?:an )?hour)\b", value)
    ninety = re.search(r"\b(?:через полтора часа|(?:in|after) one and a half hours)\b", value)
    repeat_ninety = re.search(r"\b(?:каждые полтора часа|every one and a half hours)\b", value)
    reminder = bool(re.search(r"\b(?:напомни(?:те)?|напоминай|remind me)\b", value))
    if BUSINESS.search(value):
        days, weekly = list(WEEKDAYS), True
    if WEEKEND.search(value):
        days, weekly = [5, 6], True
    tomorrow = re.search(r"\b(?:завтра|tomorrow|послезавтра)\b", value)
    today_requested = re.search(r"\b(?:сегодня|today)\b", value)
    iso = re.search(r"\b20\d\d-\d\d-\d\d\b", value)
    if (not (explicit or reminder or weekly or daily or repeated or delay or tomorrow)
            and re.search(r"\b(?:был[аио]?|вчера|прошл(?:ый|ую|ые|ом)|yesterday|last|happened)\b", value)):
        return {}
    if iso:
        try:
            date.fromisoformat(iso[0])
        except ValueError:
            return {}
    if daily:
        rule = {"kind": "daily", "at": at}
    elif weekly or (has_day and days and re.match(r"(?:по |кажд|every |each |(?:on )?\w+s\b)", has_day[0])):
        rule = {"kind": "weekly", "at": at, "days": days or [0]}
    elif repeated or repeat_ninety or re.search(r"\b(?:каждые полчаса|раз в полчаса|every half (?:an )?hour|ежечасно|hourly)\b", value):
        minutes = 60 if "hourly" in value or "ежечасно" in value else 30
        if repeated:
            minutes = _duration(value, repeated)
        elif repeat_ninety:
            minutes = 90
        rule = {"kind": "interval", "minutes": minutes}
    elif delay or half_hour or ninety:
        minutes = 90 if ninety else _duration(value, delay) if delay else 30
        if delay and clock and _unit_minutes(delay[2]) == 1440 and minutes % 1440 == 0:
            day = today + timedelta(days=minutes // 1440)
            rule = {"kind": "once", "date": day.isoformat(), "at": at}
        else:
            then = civil(now + minutes * 60 + 59, zone)
            rule = {"kind": "once", "date": then.date().isoformat(), "at": then.strftime("%H:%M")}
    elif tomorrow or iso or days or (today_requested and (clock or explicit or reminder)) or (clock and (explicit or reminder)):
        day = today + timedelta(days=2 if "послезавтра" in value else int(bool(tomorrow)))
        if days:
            day += timedelta(days=(days[0] - day.weekday()) % 7)
        if not today_requested and not tomorrow and not iso and at < "24:00" and at[3:] < "60" and calendar_time(day, at, zone) <= now:
            day += timedelta(days=7 if days else 1)
        rule = {"kind": "once", "date": iso[0] if iso else day.isoformat(), "at": at}
    elif explicit:
        rule = {"kind": "daily", "at": at}
    else:
        return {}
    rule["zone"] = zone
    message = original[offset + explicit.end():].strip(" ,:—-") if explicit else original
    source, target = "none", ""
    url = re.search(r"https://[^\s<>]+", message, flags=re.I)
    repo = re.search(r"(?:github\.com/|github\s+)([a-z0-9_.-]+/[a-z0-9_.-]+)", value)
    if reminder:
        # “Remind me to check mail” requests a reminder. It does not request mailbox access.
        pass
    elif repo and not (url and re.search("issues|/pull", url[0])):
        source, target = "github", repo.group(1).rstrip(".")
    elif url:
        source, target = "web", url[0].rstrip(").,!?»")
    elif re.search(r"\b(?:gmail|email|emails|e-mail|mail|inbox|почт\w*|письм\w*)\b", value):
        source = "mail"
    elif "freelancehunt" in value or "фрилансхант" in value:
        source = "freelancehunt"
    elif "github" in value or "гитхаб" in value:
        source = "github"
    elif re.search(r"\b(?:новост\w*|news|rss|сайт\w*)\b", value):
        source = "web"
    return {"schedule": rule, "instruction": message, "title": " ".join(message.split())[:58],
            "source": source, "target": target, "reminder": reminder and source == "none"}
