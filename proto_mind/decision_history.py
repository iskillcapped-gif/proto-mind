"""Conservative, literal decision versioning. No vector match can retire a source."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re

# A one-off must never become the default, even when an old client stored it
# as a durable statement. It remains available for explicit historical lookup.
ONCE = re.compile(
    r"(?i)\b(?:разово|однократно|только (?:на |в |для )?(?:эт\w* (?!проект\w*\b)\w+|один|одн[оу])|на этот раз|в этот раз|сегодня\w*|"
    r"временно|на время|исключени\w*|для (?:этого|одного|текущего) (?:сч[её]та|заказа|письма|запроса|документа)|"
    r"цього разу|одноразово|тимчасово|сьогодні\w*|винят\w*|(?:лише|тільки) (?:для |на )?ц\w* (?!про[еє]кт\w*\b)\w+|"
    r"(?:just |only )?(?:this (?:time|once)|today|for now)|temporarily|one[- ]off|one[- ]time|as an exception|"
    r"(?:only )?for this (?:invoice|request|order|draft|document|message)|for (?!this project only\b).{1,32} only)\b")
REASON = re.compile(r"(?i)(?:,\s*|\s+)(?:потому что|так как|поскольку|тому що|оскільки|because|so that)\s+|"
                    r"[.!]\s+(?:причина|причиною|reason)\s*[:—-]\s*")
REPLACE = re.compile(r"(?i)\b(?:вместо|замість|instead of|rather than)\s+")
# A closed grammar protects names, numbers, environment and file qualifiers.
# Nothing is stemmed, matched approximately or inferred from the newest date.
LEADER = re.compile(
    r"(?i)^(?:(?:мы )?решили|договорились|решено|с этого момента|отныне|теперь|ми вирішили|вирішили|"
    r"домовились|тепер|наше рішення|we (?:decided|agreed)|our decision is|from now on)"
    r"[\s,:—-]+(?:(?:использовать|используем|використовувати|використовуємо|(?:to )?use)\s+)?")
SCOPE_FIRST = re.compile(r"(?i)^(для [\w .-]{1,100}?)\s+(?:использовать|используем|використовувати|використовуємо)\s+(.+)$")
EFFECTIVE = re.compile(r"(?i)\b(?:с сегодняшнего дня|с сегодняшнего момента|начиная с сегодняшнего дня|"
                       r"від сьогодні|з сьогоднішнього дня|starting today|from today (?:on|onwards))\b")
QUALIFIER = re.compile(r"(?i)\s+(?=(?:для|в|на|у|при|по|for|in|on|when|as|during|under)\s)")
SWITCH = re.compile(r"(?i)^(?:перейти с |переходим с |перейти з |(?:to )?switch from )(.+?) (?:на|to) (.+)$")
UNSAFE_EDIT = re.compile(
    r"(?i)\b(?:не|либо|или|кроме|если|якщо|або|крім|except|not|unless|if|or|excluding|maybe|возможно|"
    r"предлагаю|планируем|попробовать|только|лише|тільки|only|наверное|предположительно)\b|[?;/\\«»“”\"()<>]")
ATOM = re.compile(r"[\w+$€£.-]+(?: [\w+$€£.-]+){0,3}")
# These closed, single-choice categories may justify asking a question,
# never replacement. A project can legitimately use two libraries or languages.
CURRENCIES = frozenset("usd eur uah gbp pln dollar euro pound hryvnia евро доллары гривны гривна євро долари гривні фунты злотые тенге".split())


@dataclass(frozen=True)
class Decision:
    subject: str
    value: str
    replaces: str


def _value(value):
    return {"долларов": "доллары", "доларів": "долари", "euros": "euro", "dollars": "dollar"}.get(value, value)


def is_temporary(text):
    return bool(ONCE.search(EFFECTIVE.sub("", text)))


@lru_cache(maxsize=2048)
def decision(text):
    if len(text) > 600 or is_temporary(text):
        return None
    phrase = REASON.split(" ".join(text.split()), 1)[0].casefold().rstrip(" .,!")
    phrase = " ".join(EFFECTIVE.sub("", phrase).split()).strip(" ,")
    leader = LEADER.match(phrase)
    if not leader or UNSAFE_EDIT.search(phrase):
        return None
    clause = phrase[leader.end():]
    if scoped := SCOPE_FIRST.fullmatch(clause):
        clause = scoped[2] + " " + scoped[1]
    old = ""
    switch = SWITCH.match(clause)
    if switch:
        old, clause = switch.groups()
    else:
        parts = REPLACE.split(clause)
        if len(parts) > 2:
            return None
        if len(parts) == 2:
            start, end = parts
            named, *rest = QUALIFIER.split(end, maxsplit=1)
            old = named.strip(" ,")
            clause = " ".join([start.strip(" ,"), *rest])
            if not old:
                return None
    current, *rest = QUALIFIER.split(clause, maxsplit=1)
    if not ATOM.fullmatch(current) or old and not ATOM.fullmatch(old):
        return None
    if old and (_value(old) == _value(current) or re.search(r"\b(?:and|и|та)\b", old + " " + current)):
        return None
    return Decision(rest[0] if rest else "", _value(current), _value(old))


def version_match(old, new):
    if old["kind"] != "decision" or new["kind"] != "decision" or new.get("evidence") != "statement":
        return False
    a, b = decision(old["content"]), decision(new["content"])
    return bool(a and b and b.replaces and a.subject == b.subject and a.value == b.replaces)


def named_candidates(rows, item):
    """An unqualified correction cannot pick one of several named scopes."""
    edit = decision(item["content"])
    if not edit or not edit.replaces:
        return []
    matches = []
    for row in rows:
        if row["state"] != "active" or row["body"]["kind"] != "decision":
            continue
        other = decision(row["body"]["content"])
        if other and other.value == edit.replaces and (not edit.subject or other.subject == edit.subject):
            matches.append(row)
    return matches


def temporal(body):
    if not body.get("fields") and is_temporary(body["content"]):
        return "exception"
    return "current"


def source(row, relation="source"):
    """Minimal navigation proof. Do not copy a conversation or an account label."""
    info = {key: row[key] for key in ("id", "run_id", "provider", "saved_at")}
    body = row["body"]
    return {**info, "relation": relation, "verification": body["verification"], "temporal": row["temporal"],
            "conversation_id": row.get("conversation_id", ""), "input_sha256": row.get("input_sha256", ""),
            "excerpt": body["content"][:360], "kind": body["kind"]}


def annotate(row, *, historical=False):
    """Qualify a copy for the model without changing immutable note text or IDs."""
    state = row["temporal"]
    label = {"exception": "one-off exception, not a default", "ambiguous": "unresolved choice, ask before relying",
             "previous": "superseded, historical only", "current": "current"}.get(state, state)
    if historical and state == "current":
        label = "historical context only"
    # Preserve the operator's literal basis. A full 1000-character basis is
    # legal in the v1 client and cannot safely be shortened or prefixed.
    if row["origin"] == "manual" and label == "current":
        return row
    prefix = f"{row['saved_at']} · {label} · "
    return {**row, "body": {**row["body"], "basis": (prefix + row["body"]["basis"])[:1000]}}
