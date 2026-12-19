"""Incremental, local connections between independently evidenced project notes.

Only new candidates drive matching. We persist the supporting IDs, never a
second copy of another chat or a generated assertion. Links are projections:
at read time both ends must still be usable.
"""
from __future__ import annotations

from functools import lru_cache
import re

from proto_mind.decision_history import REASON, source, temporal
from proto_mind.learning_candidates import candidate_key
from proto_mind.project_recall_search import qualifiers
from proto_mind.semantic_recall import concepts, in_subject, named_subjects, WEAK

PROVEN = {"checked", "applied_checked", "accepted"}
TOPIC_NOISE = frozenset("""
клиент клиента наш проекта проект наша наши этого этот разрешено обязательно нельзя только можно решили договорились
должен должно должна будет делать нужно должны важно цель причины причина чтобы хранить работать потому
this must requires our client decision agreed because since goal reason prefer should need always have using want
потрібно проєкт мета завжди цього цьому проекті важливо обовязково
""".split()) | WEAK
GOAL = re.compile(r"(?i)^(?:наша цель|моя цель|цель проекта|мы хотим|мета про[еє]кту|наша мета|our goal|the project goal)\b")
HARDWARE = re.compile(r"(?i)\b(?:macbook|imac|mac mini|mac studio|rtx \d{4}|radeon \w+)\b")
ON_DEVICE = re.compile(r"(?i)\b(?:локальн\w* модел\w*|локальн\w* ші|local (?:models?|llms?)|on-device inference|ollama)\b")
NAMED = re.compile(r"\b[A-ZА-ЯІЇЄ][\w.-]{3,}\b")


def facet(body):
    if body.get("evidence") in PROVEN:
        return "checked"
    if body.get("evidence") != "statement":
        return ""
    if body["kind"] in {"decision", "constraint"}:
        return body["kind"]
    if body["kind"] != "project_fact":
        return ""
    if GOAL.search(body["content"]):
        return "goal"
    return "reason" if REASON.search(body["content"]) else "fact"


@lru_cache(maxsize=1200)
def _features(text):
    terms = frozenset(concepts(text) - TOPIC_NOISE)
    names = {name.casefold() for name in NAMED.findall(text[1:])} & terms
    return terms, names, qualifiers(text, document=True)


def match(left, right):
    a, b = facet(left), facet(right)
    if (not a or not b or candidate_key(left) == candidate_key(right)
            or temporal(left) == "exception" or temporal(right) == "exception"):
        return None
    x, y = left["content"], right["content"]
    left_subjects, right_subjects = named_subjects(x), named_subjects(y)
    if left_subjects and right_subjects and not left_subjects & right_subjects:
        return None
    if a == b == "fact" and ((ON_DEVICE.search(x) and HARDWARE.search(y)) or
                             (HARDWARE.search(x) and ON_DEVICE.search(y))):
        return "local_models", 2
    if a == b or not ({a, b} & {"decision", "constraint", "goal", "checked"}):
        return None
    first, p, env1 = _features(x)
    second, q, env2 = _features(y)
    if any(u and v and not u & v for u, v in zip(env1, env2)):
        return None
    shared = first & second
    if not shared or (len(shared) < 2 and not shared & p & q):
        return None
    if first == second or (p and q and not p & q):
        return None
    return ("checked_context" if "checked" in (a, b) else "constraint" if "constraint" in (a, b)
            else "rationale"), len(shared) + bool(p & q)


def supports(book, item, conversation):
    if not book.workspace or not facet(item):
        return []
    ranked = []
    for row in book.rows.values():
        if (row["origin"] == "manual" or row["state"] != "active" or row["temporal"] != "current"
                or row["conversation_id"] == conversation or row["unhelpful"] > row["helpful"]
                or row["id"] == item.get("supersedes_id")):
            continue
        relationship = match(item, row["body"])
        if relationship:
            ranked.append((relationship[1] + row["quality"], row["saved_at"], row["id"], row["conversation_id"]))
    picked, used = [], set()
    for _, _, key, chat in sorted(ranked, reverse=True):
        if chat not in used:
            picked.append(key)
            used.add(chat)
        if len(picked) == 2:
            break
    return picked


def connections(book, item, conversation):
    """No dangling source is ever quoted, even if its old immutable ID remains."""
    links = []
    for identifier in item.get("related_ids", ()):
        other = book.rows.get(identifier)
        if (not other or other["state"] != "active" or other["temporal"] != "current"
                or other.get("conversation_id") in {conversation, None} or other["unhelpful"] > other["helpful"]):
            continue
        match_result = match(item, other["body"])
        if match_result:
            links.append({**source(other, "related"), "connection": match_result[0],
                          "facet": facet(other["body"]), "hypothesis": True})
    return links


def connect_ranked(query, ranked, active):
    """Keep both sources visible in the receipt. No independent evidence = no inference."""
    if not ranked:
        return ranked
    if not any(row.get("connections") for row in active):
        return ranked
    eligible = {r["id"]: r for r in in_subject(active, query)}
    links = {}
    for row in active:
        for link in row.get("connections", ()):
            if row["id"] not in eligible or link["id"] not in eligible:
                continue
            if link["connection"] == "local_models" and not (ON_DEVICE.search(query) or HARDWARE.search(query)):
                continue
            links.setdefault(row["id"], {})[link["id"]] = link["connection"]
            links.setdefault(link["id"], {})[row["id"]] = link["connection"]
    if not links:
        return ranked
    first = ranked[0]
    neighbors = links.get(first["id"], {})
    # Do not let a wordless answer-style match pull in project details.
    if not neighbors:
        return ranked
    # Prefer a separately matching source. A complementary note may fill a
    # spare slot, but never displace two independently relevant notes.
    other = next((r for r in ranked[1:3] if r["id"] in neighbors), None)
    if not other and len(ranked) < 3:
        required = qualifiers(query)

        def fits(key):
            content = eligible[key]["body"]["content"]
            available = qualifiers(content, document=True)
            # Local hardware complements an on-device query even when the
            # original statement named the Mac but didn't say "local".
            if (neighbors[key] == "local_models" and HARDWARE.search(content)
                    and ON_DEVICE.search(query) and not available[2]):
                available[2].add("local")
            return all(not want or want & have for want, have in zip(required, available))

        compatible = (eligible[k] for k in neighbors if fits(k))
        other = max(compatible, key=lambda r: (r["quality"], r["saved_at"], r["id"]), default=None)
        if other:
            ranked = ranked + [other]
    if not other:
        return ranked
    context = {"local_models": "Check device suitability for local models. Hardware capability is unverified.",
               "checked_context": "Check if the earlier result applies under these conditions.",
               "constraint": "Consider whether this constraint explains or limits the choice.",
               "rationale": "These notes may describe the goal and rationale of the same choice."}[neighbors[other["id"]]]
    # Both entries are bounded (< 2200 characters plus basis) and occupy the
    # first two slots. No unlisted snippet is smuggled into a note's basis.
    basis = first["body"]["basis"] + " · Possible link to " + other["id"] + " (hypothesis only). " + context
    return [dict(first, body={**first["body"], "basis": basis}), other] + [
        r for r in ranked[1:] if r["id"] != other["id"]]
