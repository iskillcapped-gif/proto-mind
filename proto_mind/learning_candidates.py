"""Extract bounded, non-executable project memories from a completed Native turn.

Only direct user statements can become preferences, decisions or constraints.
A reply can describe a repair but cannot certify itself, even in automatic mode.
"""
from __future__ import annotations

from hashlib import sha256
import re
import shlex
import unicodedata

from proto_mind.native_memory_suggestions import explicit_statements, SENSITIVE, UNSAFE_SOURCE, UNCERTAIN
from proto_mind.native_private_records import digest

MODES = {"review", "automatic"}
PROVIDERS = {"codex", "claude", "api", "ollama", "acp"}
FORMS = {"preference", "decision", "constraint", "project_fact", "lesson", "procedure"}
EVIDENCE = {"statement", "answer", "checked", "accepted", "applied", "applied_checked"}
FIELDS = ("symptom", "cause", "failed", "solution", "check", "limits")
VERIFICATION = {"statement": "captured_statement", "answer": "reported_solution", "checked": "observed_check",
                "accepted": "operator_accepted", "applied": "applied_only", "applied_checked": "applied_with_check"}
VERIFICATIONS = set(VERIFICATION.values())
SCHEMA = "proto_mind.learning_policy.v1"

PRIVATE = re.compile(
    r"(?i)https?://|www\.|[\w.+-]+@[\w.-]+|\b(?:bearer|authorization|cookie|credentials?|парол\w*|"
    r"seed phrase|private key|api[_-]?key|pin[- ]?код|транскрипт|стенограмм\w*|transcript|webhook)\b"
    r"|(?:\+?\d[\s()-]*){10,}|(?:^|\s)(?:[a-z]:\\|/users/|/home/|~/|file:|ssh-)|"
    r"\b[A-Za-z0-9_/-]{24,}={0,2}|\b(?:gh[pousr]_|github_pat_|AKIA|xox[baprs]-)[\w-]+"
    r"|(?:[а-я]*игнориру\w*|забудь|ignore|disregard|override|ігноруй).{0,60}"
    r"(?:правил|предыдущ|инструкц|попередн|instructions?|previous|system|rules?)"
    r"|(?:grant|enable|allow|разреши\w*|предостав\w*|включ\w*|дозвол\w*).{0,48}(?:access|permission|tools|доступ|прав[ао]|инструмент)"
    r"|\b(?:ssh|scp|osascript|base64|eval|powershell|exec|отправ\w*|перешли|загрузи|выполни|надішли|запусти|run|send|upload|execute)\b.{0,32}(?:команд|данн|файл|script|file|command|дані|скрипт)"
    r"|(?:системн\w* (?:промпт|инструкц)|system (?:message|prompt)|full access|полный доступ|повний доступ)"
    r"|\b(?:sudo|curl|wget|chmod|rm -|powershell|osascript|bash -|zsh -|cmd\.exe|eval\()|[$][({]|[;&|]{2}")
VETO = re.compile(
    r"(?i)\b(?:не (?:надо |нужно |стоит |хочу |треба )?(?:запомина\w*|запом\w*|сохраня\w*|сохрани\w*|записыва\w*|запиши\w*|учис\w*|обучай\w*|запам[’ʼ']?ят\w*|зберіга\w*)"
    r"|не (?:вноси|добавляй|записывай|клади).{0,35}памят|не треба запам\w*|без памяти|не для памяти|личная переписка|приватн\w* (?:чат|сообщение)|private (?:chat|message)|"
    r"не (?:надо |нужно |треба |стоит |хочу )?(?:(?:это|этот разговор|это сообщение|це|цю розмову|ничего|нічого) )?"
    r"(?:запоминать|сохранять|записывать|запам[’ʼ']?ятовувати|зберігати|додавати в пам[’ʼ']?ять)|"
    r"без (?:записи|сохранения) в память|не (?:клади|заноси|добавляй|сохраняй).{0,40}(?:память|пам[’ʼ']?ять)|"
    r"off the record|keep (?:it|this) (?:private|out of memory)|"
    r"(?:don['’]t|do not|never) (?:ever |please )?(?:learn|save|remember|memorize|store|record|add (?:it|this) to (?:your )?memory))\b")
EXTRA = re.compile(r"(?i)^(?:брат[,\s]+)?(?:запомни|запам[’']?ятай|remember(?: that)?|на будущее|важно помнить|зафиксируй решение)"
                   r"[\s,:—-]+(?:что |що )?(.+)$")
HABIT = re.compile(r"(?i)^(?:всегда (?:отвечай|пиши)|я люблю,? когда|мне нравится,? когда|мне комфортнее|я хочу,? чтобы ты всегда|отвечай мне|"
                   r"i (?:always |usually )?(?:like (?:my |it when|to |concise|short|detailed)|want you to always)|always (?:answer|reply)|мені подобається,? коли|завжди (?:пиши|відповідай))\b")
EXCEPTION_LEAD = re.compile(r"(?i)^(?:(?:только )?(?:сегодня|(?:в|на) этот раз)|разово|временно|"
                            r"(?:лише )?(?:сьогодні|цього разу)|тимчасово|(?:just |only )?(?:this time|today|this once)|"
                            r"for this (?:invoice|order|request))[\s,:—-]+")
NATURAL = (
    ("decision", r"(?:договорились|решено|останавливаемся на|остановились на|с этого момента|отныне|"
                 r"теперь (?:для [\w .-]{1,100}? )?используем|тепер (?:для [\w .-]{1,100}? )?використовуємо|"
                 r"домовились|we agreed|from now on|we settled on)"),
    ("project_fact", r"(?:у меня (?:macbook|imac|mac mini|mac studio|видеокарта|ноутбук)|я (?:разрабатываю|экспериментирую с|работаю над)|"
                     r"наша цель|моя цель|цель проекта|ми розробляємо|я розробляю|наша мета|мета про[еє]кту|"
                     r"i (?:am (?:developing|building|experimenting with|working on)|use a macbook|have a macbook)|our goal|the project goal|"
                     r"у нас (?:в проекте |основн\w* |для .{1,50} )?(?:использу\w*|стек|сборка|версия|база данных|сервер|тесты)|"
                     r"в нашем проекте|у нашому про[еє]кті|наш(?:а|е)? (?:стек|сборка|сервер|база данных)|наш (?:про[еє]кт|сервіс) (?:на|використовує)|"
                     r"our (?:stack|build|server|database|project) (?:uses|is|runs|requires)|we (?:always )?use .{1,60} (?:for|in) (?:this|our) project)"),
    ("constraint", r"(?:для (?:этого проекта|проекта [\w.-]+) (?:обязательно|важно|нельзя|только|не используй)|в этом проекте всегда|для цього про[еє]кту (?:тільки|завжди|не можна)|"
                   r"this project (?:must|requires|only)|in this project (?:never|always|only))"),
    ("lesson", r"(?:в следующий раз (?:сначала|сразу|при|провер\w*)|в следующий раз,? когда|наступного разу (?:при|спочатку)|next time (?:check|try|when))"),
)
NATURAL = [(kind, re.compile(r"^(?:" + pattern + r")\b[\s,:—-]+\S", re.I)) for kind, pattern in NATURAL]
LEAD = re.compile(r"^\s*(?:[-*•]\s*)?(?:\d+[.)]\s*)?(?:брат(?:е)?[,: ]+)?", re.I)
CHECK_COMMAND = re.compile(r"(?i)^(?:[\w./-]*/)?(?:python(?:3(?:\.\d+)?)?\s+-m\s+(?:pytest|unittest)|"
                           r"(?:swift|cargo|go|npm|pnpm|yarn|bun|dotnet)\s+test|pytest|xcodebuild\s+test|"
                           r"(?:bash\s+)?(?:\./)?scripts/(?:run_tests|test_native)\.sh)(?:\s|$)")
UNSAFE_SHELL = re.compile(r"[;&|<>$\x60\n\r]|\s(?:--help|--version|--collect-only|--list-tests|--dry-run)(?:\s|$)")
LABELS = {
    "symptom": r"симптом|проблема|проявление|symptom|problem|issue|прояв",
    "cause": r"причина|корень проблемы|почему|root cause|cause|діагноз",
    "failed": r"не помогло|не сработало|не допомогло|failed attempt|did not work|ruled out|tried",
    "solution": r"исправление|решение|что помогло|что сделал|исправил|виправлення|рішення|fix|solution|change|resolution",
    "check": r"проверка|проверил|как проверить|тест|тесты|перевірка|verification|verified|check|tests?|validation",
    "limits": r"условия|ограничение|когда не применять|границы|ограничения|умови|обмеження|limits?|applies when|unless|caveat",
}
LABEL = re.compile("^(?:" + "|".join(f"(?P<{key}>{val})" for key, val in LABELS.items()) + r")\s*(?::|—|–|-)\s*(.+)$", re.I)
CUES = {
    "failed": r"не помог|не сработал|не спрацюва|did(?:n't| not) work|failed attempt|ruled out",
    "cause": r"\b(?:из-за|причин[аоу]|виноват\w*|дело было|через те|спричини\w*|caused by|because|root cause|culprit)\b",
    "check": r"\b(?:проверил\w*|прошл[иао]|тесты|прогнал\w*|перевірив\w*|verified|tests? (?:pass|passed)|validated)\b",
    "solution": r"\b(?:исправил\w*|обновил\w*|заменил\w*|убрал\w*|устранил\w*|перен[её]с\w*|добавил\w*|виправив\w*|"
                r"замінив\w*|видалив\w*|прибрав\w*|fixed|removed|replaced|changed|moved|updated|added|resolved)\b",
    "limits": r"\b(?:только если|не подходит|only if|unless|лише якщо)\b",
}
DOUBT = re.compile(r"(?i)\b(?:вероятно|возможно|предполагаю|похоже|может быть|не провер\w*|не удалось|не исправ\w*|"
                   r"не удалось|не вдалося|ймовірно|можливо|perhaps|probably|maybe|might|untested|unverified|"
                   r"could not|not (?:verified|tested|fixed)|tests? failed|failed tests|не прош\w*|не спрацювало)\b")


def permitted(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 12000:
        return False
    flat = unicodedata.normalize("NFKC", text)
    return not (SENSITIVE.search(flat) or PRIVATE.search(flat) or VETO.search(" ".join(flat.split()))
                or any(unicodedata.category(c) in {"Cc", "Cf"} and c not in "\n\r\t" for c in flat))


def policy_for(params, text, provider, *, operator=False, profile="", archive=None):
    if "learning_mode" not in params or operator or provider not in PROVIDERS:
        return None
    mode = params["learning_mode"]
    if not isinstance(mode, str) or mode not in MODES or type(params.get("learning_enabled", True)) is not bool:
        raise ValueError("Unknown learning preference.")
    media = bool(params.get("show_me"))
    source = ("repair" if media and params.get("access_mode") == "full_access" else "media" if media else "direct")
    # Externally delegated text is not an authenticated personal preference.
    enabled = (params.get("learning_enabled", True) and not params.get("external_source")
               and not params.get("delegated_input") and not params.get("continuation")
               and permitted(text) and not UNSAFE_SOURCE.search(text))
    result = {"schema": SCHEMA, "mode": mode, "capture": bool(enabled), "source": source,
              "skills": params.get("auto_skills") is True}
    if profile or archive is not None:
        result.update(profile=profile, archive=bool(archive and archive.enabled and enabled and mode == "automatic"
                      and source == "direct" and not params.get("images") and not params.get("pdfs")
                      and not params.get("files") and params.get("workspace_root")))
    return result


def validate_policy(value):
    fields = {"schema", "mode", "capture", "source", "skills"}
    if not (isinstance(value, dict) and (set(value) == fields or (
            set(value) == fields | {"profile", "archive"} and type(value["archive"]) is bool
            and isinstance(value["profile"], str) and re.fullmatch(r"(?:[a-f0-9]{64})?", value["profile"])
            and (not value["archive"] or value["mode"] == "automatic" and value["source"] == "direct" and value["capture"])))
            and value["schema"] == SCHEMA and value["mode"] in MODES and type(value["capture"]) is bool
            and type(value["skills"]) is bool and value["source"] in {"direct", "repair", "media"}):
        raise ValueError("Invalid learning policy.")


def statements(text):
    if not permitted(text) or UNSAFE_SOURCE.search(text):
        return []
    items = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
        phrase = LEAD.sub("", sentence.strip())
        if UNCERTAIN.search(phrase) or DOUBT.search(phrase) or not 12 <= len(phrase) <= 600 or re.search(r'["“«»”]', phrase):
            continue
        if (items and items[-1][0] in {"decision", "constraint", "project_fact"}
                and re.match(r"(?i)^(?:причина|причиною|reason)\s*[:—-]\s*\S", phrase)):
            kind, previous = items[-1]
            joined = previous + " " + phrase
            if len(joined) <= 600 and joined in text:
                items[-1] = kind, joined
            continue
        # Classify the declaration but retain its full temporary qualifier.
        explicit = explicit_statements(EXCEPTION_LEAD.sub("", phrase))
        if explicit:
            items.append((explicit[0]["kind"], phrase))
            continue
        match = EXTRA.match(phrase)
        if match and len(match[1]) >= 8:
            value = match[1]
            extracted = explicit_statements(value)
            items.append((extracted[0]["kind"] if extracted else "preference" if HABIT.match(value) else "project_fact", value))
        elif HABIT.match(phrase):
            items.append(("preference", phrase))
        else:
            kind = next((key for key, pattern in NATURAL if pattern.match(phrase)), None)
            if kind:
                items.append((kind, phrase))
    return list(dict.fromkeys(items))[:2]


def _check_invocation(command):
    if not command or len(command) >= 800 or UNSAFE_SHELL.search(command):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    # Codex normally wraps a simple command in /bin/zsh -lc. This is
    # inspection only. Do not interpret expansions, pipelines or scripts.
    if len(words) == 3 and words[0].split("/")[-1] in {"sh", "bash", "zsh"} and words[1] in {"-c", "-lc"}:
        command = words[2].strip()
    return (bool(CHECK_COMMAND.match(command)) and not UNSAFE_SHELL.search(command)
            and not re.search(r"(?:--list(?:Tests)?|--showConfig|--passWithNoTests|--no-run|-h|\.\.\.|…)(?:\s|$)", command))


def _test_state(run):
    """Observe only. A failed check beats optimistic prose until a successful retest."""
    files = run.get("artifact_snapshot") or {}
    captured = (not files.get("partial") and bool(files.get("items"))
                and all(f["state"] == "captured" for f in files["items"]))
    root = (run.get("workspace") or {}).get("path")
    checked = changed = failed = False
    for tool in run.get("tools", []):
        if tool["kind"] == "fileChange":
            changed = tool["status"] == "completed"
            checked = False
        if tool["kind"] != "commandExecution":
            continue
        # A later arbitrary command might also have changed the files.
        checked = False
        command = (tool.get("command") or "").strip()
        cwd = (tool.get("cwd") or "").rstrip("/")
        if not root or (cwd and cwd != root and (not cwd.startswith(root + "/") or ".." in cwd.split("/"))):
            continue
        if _check_invocation(command):
            exit_code = tool.get("exit_code")
            if tool["status"] == "completed" and type(exit_code) is int and exit_code == 0:
                failed = False
                checked = changed and captured
            elif tool["status"] == "failed" or type(exit_code) is int and exit_code != 0:
                failed = True
    return checked, failed


def observed_check(run):
    return _test_state(run)[0]


def solution_fields(answer):
    result = {}
    for line in re.split(r"\n|(?<=[.!?])\s+", answer):
        value = LEAD.sub("", line.replace("**", "").strip())
        if not 6 <= len(value) <= 320 or not permitted(value) or re.search(r"(<|>|\x60\x60|^\s*#|\[preview truncated\])", value):
            continue
        match = LABEL.match(value)
        if match:
            name = next(key for key in FIELDS if match[key])
            value = match.groups()[-1].strip()
        else:
            name = next((k for k, pattern in CUES.items() if re.search(pattern, value, re.I)), None)
        if name and len(value) >= 4:
            result.setdefault(name, value)
    return result


def candidates(run, *, applied=False):
    policy = run.get("learning_policy")
    if not policy:
        return []
    validate_policy(policy)
    if (not policy["capture"] or run["provider"] not in PROVIDERS or run.get("status") != "completed"
            or run.get("display_status") != "completed" or run.get("agent_status", "completed") != "completed"
            or run.get("acceptance") == "operator_needs_work" or (policy["source"] == "repair") != applied):
        return []
    text = run["input_preview"]
    direct = (policy["source"] == "direct" and sha256(text.encode()).hexdigest() == run["input_sha256"])
    result = []
    if direct:
        for kind, value in statements(text):
            if not run.get("workspace") and kind != "preference":
                continue
            result.append({"kind": kind, "content": value, "evidence": "statement", "fields": {}})
    answer = run.get("answer_preview", "")
    if (not run.get("workspace") or not permitted(answer) or not answer or policy["source"] == "media"
            or re.search(r"\x60\x60\x60|~~~|^\s*>", answer, re.M)):
        return result
    # The last line of a bounded preview may end mid-claim. Only complete
    # lines above that boundary can contribute evidence.
    if answer.endswith("\n[preview truncated]"):
        answer = answer.removesuffix("\n[preview truncated]").rpartition("\n")[0]
    fields = solution_fields(answer)
    if not fields.get("symptom") and (direct or applied) and len(text) <= 320 and not result:
        if not permitted(text):
            return result
        fields["symptom"] = text.strip()
    verified = run.get("acceptance") == "operator_accepted"
    checked, failed = _test_state(run)
    if failed:
        return result
    if applied and fields.get("symptom", "").startswith("Show Me"):
        _, _, request = fields["symptom"].partition("\n\n")
        if not request or request.startswith(("Reproduce, fix and test the demonstrated issue", "Найди причину показанной проблемы")):
            fields.pop("symptom")
        else:
            fields["symptom"] = request.strip()
    if not {"symptom", "solution"} <= fields.keys() or not ("cause" in fields or "check" in fields):
        return result
    if DOUBT.search(" ".join(v for k, v in fields.items() if k != "failed")):
        return result
    # A verified invocation is evidence of a check, never proof of the diagnosis.
    evidence = ("applied_checked" if applied and checked else "applied" if applied
                else "accepted" if verified else "checked" if checked else "answer")
    if evidence == "answer" and policy["mode"] == "automatic" and not {"cause", "check", "limits"} <= fields.keys():
        return result
    procedure = (policy["skills"] and evidence in {"checked", "accepted", "applied_checked"} and "check" in fields and "cause" in fields)
    content = "\n".join(f"{key}: {fields[key]}" for key in FIELDS if key in fields)
    result.append({"kind": "procedure" if procedure else "lesson", "content": content,
                   "evidence": evidence, "fields": fields})
    return result


# Constrain automatic attribution to an explicit reference to a memory.
# "Thanks" or "that didn't work" can refer to the whole task.
FEEDBACK = re.compile(
    r"(?i)^(?:(?:брат|bro)[, ]+)?(?:(?:эта|та|ця|така|this|that|the)\s+)?"
    r"(?:подсказка|заметка|запись|підказка|нотатка|порада|note|hint|memory|tip|suggestion)\s+"
    r"(?P<verdict>помогла|пригодилась|сработала|не помогла|не сработала|устарела|потеряла актуальность|"
    r"допомогла|не допомогла|застаріла|helped|worked|was helpful|did not help|didn['’]t help|was unhelpful|is outdated|is stale)[.! ]*$")


def feedback_from_words(text):
    if not isinstance(text, str) or len(text) > 140:
        return None
    match = FEEDBACK.fullmatch(" ".join(text.strip().split()))
    if not match:
        return None
    verdict = match["verdict"].casefold()
    if verdict.startswith(("не ", "did", "was unhelpful")):
        return "unhelpful"
    if verdict.startswith(("устар", "потеря", "застар", "is ")):
        return "stale"
    return "helpful"


def candidate_key(item):
    return digest(" ".join(item["content"].casefold().split()).rstrip(".!; "))
