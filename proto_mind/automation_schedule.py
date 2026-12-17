"""Local civil schedules shared by both desktops. All persisted instants are UTC seconds."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc
WEEK = list(range(7))
WEEKDAYS = WEEK[:5]
MIN_INTERVAL = 5


class Invalid(ValueError):
    """Codes, never raw provider responses, credentials or user data."""


def zone(name):
    if name == "local":
        return None
    if name == "UTC":
        return UTC
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){1,2}", name):
        raise Invalid("zone")
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError, OSError):
        raise Invalid("zone") from None


def civil(stamp, name="local"):
    return datetime.fromtimestamp(stamp, tz=zone(name))


def calendar_time(day, at, name):
    """Earliest occurrence on a fall-back day; advance over a missing wall time."""
    hour, minute = map(int, at.split(":"))
    value = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone(name))
    for _ in range(181):
        stamp = int(value.timestamp())
        if civil(stamp, name).replace(tzinfo=None) == value.replace(tzinfo=None):
            return stamp
        value += timedelta(minutes=1)
    raise Invalid("time")


def schedule(raw):
    if not isinstance(raw, dict):
        raise Invalid("schedule")
    kind, name = raw.get("kind"), raw.get("zone", "local")
    zone(name)
    clean = {"kind": kind, "zone": name}
    if kind == "interval":
        minutes = raw.get("minutes")
        if type(minutes) is not int or not MIN_INTERVAL <= minutes <= 43_200:
            raise Invalid("interval")
        return dict(clean, minutes=minutes)
    at = raw.get("at")
    if not isinstance(at, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", at):
        raise Invalid("time")
    clean["at"] = at
    if kind == "once":
        try:
            day = date.fromisoformat(raw.get("date"))
            if not 1971 <= day.year < 2100:
                raise Invalid("date")
            clean["date"] = day.isoformat()
        except (TypeError, ValueError):
            raise Invalid("date") from None
    elif kind == "weekly":
        days = raw.get("days")
        if not isinstance(days, list) or not days or any(type(i) is not int or i not in WEEK for i in days):
            raise Invalid("days")
        clean["days"] = sorted(set(days))
    elif kind != "daily":
        raise Invalid("schedule")
    return clean


def next_slot(rule, after, *, previous=None):
    """Return one future slot. Coalescing never replays intervals missed while asleep."""
    name, kind = rule["zone"], rule["kind"]
    if kind == "interval":
        step = rule["minutes"] * 60
        if previous is None:
            return after + step
        return previous + (max(0, after - previous) // step + 1) * step
    if kind == "once":
        point = calendar_time(date.fromisoformat(rule["date"]), rule["at"], name)
        return point if point > after else None
    first = civil(after, name).date()
    for delta in range(8):
        day = first + timedelta(days=delta)
        if kind == "weekly" and day.weekday() not in rule["days"]:
            continue
        stamp = calendar_time(day, rule["at"], name)
        if stamp > after:
            return stamp
    raise Invalid("schedule")


def local_signature(stamp):
    value = datetime.fromtimestamp(stamp, UTC).astimezone()
    return value.strftime("%z %Z")


def day_key(stamp, name):
    return civil(stamp, name).date().isoformat()


def recalculate(rule, previous, now):
    """Re-anchor future local wall times after travel; never create an extra past due slot."""
    if rule["zone"] != "local" or rule["kind"] == "interval" or not previous:
        return previous
    if previous <= now:
        return previous
    return next_slot(rule, now) or now
