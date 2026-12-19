"""Hybrid search. Scope and file/service/environment checks precede ranking.

The score only orders current, eligible records. It is neither a probability
nor evidence that the old diagnosis is correct for the new request.
"""
from collections import Counter
import re

from proto_mind.project_recall_search import qualifiers
from proto_mind.project_recall_terms import content_terms
from proto_mind.recall_vectors import FILLER, cosine, encode
from proto_mind.text_normalization import normalize_text

# Static subword embeddings struggle with inflection, numbers, and short queries.
# Co-occurring concepts complement the dense channel. Never map 'место' directly
# to a ticket, or 'два' on its own to a repeated action.
FAMILIES = (
    "click clicks clicking tap tapped pressing клик клика клики клике кликов кликнул кликнуло кликать нажал нажимаю нажатие нажатии нажатия нажатий натиснув натискання клацання кліку клік",
    "duplicate duplicated doubling doubles twice double duplicates дублируется дублируются дублирование двойной двойное двойном повторное повторная повторную дважды удваивает удвоилась удваивается удваиваются удвоение подвоює подвоюється двічі подвійне подвійного дублюється",
    "ticket tickets билет билета билеты билетов билете квиток квитки квитків квитка",
    "add added adding adds addition добавляет добавляются добавление добавления добавлении добавляется добавлять додає додаються додавання",
    "seat seats seating кресло кресла кресел место мест места місця місце місць",
    "order orders cart basket корзине корзина корзины заказ заказе заказа кошику кошик замовлення замовленні",
    "handler handlers обработчик обработчика обработчики обробник обробника",
    "subscription subscriptions subscriber подписка подписку подписки подписок підписка підписки підписку",
    "sound audio volume звук звука звуком звуковые громкость громкости гучність гучності звуку",
    "restart restarting relaunch reopened reboot перезапуск перезапуске перезапуска перезагрузки перезапуску перезавантаження",
    "exit closing quit выход выходе выхода закрытии закрытия виході виходу закритті",
    "loss loses lost reset resets forgets forgetting исчезают теряет теряются сбрасывается сбрасываются пропадает пропал слетает слетают зникає зникають втрачає скидається",
    "login authentication sign-in signin авторизация авторизации вход входе входа вхід входу",
    "crash crashes crashing hang hangs freeze freezes падает падение вылетает зависает зависание зависла завис зависло завмирає вилітає",
    "charging charged charge debit списание списания списали списывает списываются списывать списывается списання списано",
    "payment оплате оплатой оплаті платежом платежем",
    "money funds деньги денег гроші коштів кошти",
    "refund refunds возврат возврате возврата повернення",
    "microphone mic microphones микрофон микрофона микрофону микрофоном мікрофон мікрофона мікрофону",
    "dictation диктовка диктовке диктовки диктовку диктування",
    "database databases sql субд",
    "query queries запрос запросам запросов запросы запит запити запитів",
    "slow slower slowest latency медленный медленно медленным тормозит тормозят повільно повільні",
    "save saved saving сохранение сохранения сохранять сохраняем сохраняется збереження зберігається",
    "estimate estimates смета сметы смету смете сметой кошторис кошторису кошторисі",
    "currency currencies валюта валюте валюту валюты валютой валюті валюти",
    "dollar dollars доллары доллар долларах долларов долларами долари доларів доларах",
    "euro euros евро євро",
    "model models llm llms модель модели моделью моделей моделями моделях моделям моделі",
)
ALIASES = {word: family.split()[0] for family in FAMILIES for word in family.split()}
GENERIC = frozenset("""
один одно одна раз два две дві одне one two again only same more так без тоже другой теперь ему слишком мой хочу будет можно
про при из-за под над как уже все еще это тот либо или него тут оно после чем также еще есть когда вот вообще время затем сначала нужно тоже пожалуйста почему
приложение приложении приложения программа программе app application проблема проблеме проблема issue problem today prior future вывод будущее
запомни запамятай считаю надо важное важный всегда prefer decided мне удобнее предпочитаю решили считаем використовуємо хотим хотів
""".split()) | FILLER
WEAK = {"click", "duplicate", "order", "seat", "add", "handler", "event", "событие", "subscription",
        "exit", "restart", "loss", "save", "crash", "error", "configuration", "test", "file", "local", "build",
        "slow", "money", "query"}
# A payment, a reservation, or a message can share verbs without sharing a diagnosis.
SUBJECTS = {"ticket", "charging", "sound", "login", "payment", "refund", "database", "microphone", "dictation"}

# A workspace can hold proposals for several clients. Require a literal named
# subject before comparing topical similarity. Do not guess names from the
# capital letter at the beginning of an arbitrary sentence.
_LABEL = (r"(?i:про[еє]кт(?:а|у|ом|е|і)?|клиент(?:а|у|ом|е)?|клієнт(?:а|у|ом|і)?|смет[аыуе]|"
          r"кошторис(?:у|ом|і)?|заказ(?:а|ом|у|е)?|client|customer|project|estimates?|proposals?|quotes?|budget)")
_NAME = r"([A-ZА-ЯІЇЄҐЁ][\w-]{2,})"
_AFTER = re.compile(r"\b" + _LABEL + r"\s+(?:(?i:for|для|по|of)\s+)?[«“\"]?" + _NAME + r"\b")
_BEFORE = re.compile(r"\b" + _NAME + r"(?:(?:'|’)s)?\s+" + _LABEL + r"\b")
_NON_NAMES = frozenset("our the new this your what which how why project client customer budget estimate "
                       "чей наш ваш что как для про новый смета проект клиента проекта usd eur uah".split())


def named_subjects(text):
    return {m.casefold() for pattern in (_AFTER, _BEFORE) for m in pattern.findall(text)} - _NON_NAMES


def in_subject(records, query):
    """Keep unscoped defaults. Don't quote an unnamed chat to justify a named client's choice."""
    tagged = [(r, named_subjects(r["body"]["content"])) for r in records]
    known = {name for _, names in tagged for name in names}
    requested = named_subjects(query) | (set(re.findall(r"[\w-]+", query.casefold())) & known)
    if not requested:
        return [row for row, _ in tagged]
    result = []
    for row, names in tagged:
        if names:
            if names & requested:
                result.append(row)
        elif row.get("origin") != "archive" or requested & set(re.findall(r"[\w-]+", row["body"]["content"].casefold())):
            result.append(row)
    return result


def concepts(text):
    words = content_terms(text) - GENERIC
    result = {ALIASES.get(w, w) for w in words}
    raw = normalize_text(text)
    if re.search(r"\b(?:локальн\w* (?:модел\w*|ші)|local (?:models?|llms?)|on-device inference|ollama)\b", raw):
        result.add("on_device_models")
    if re.search(r"\b(?:баз\w{0,3} данн\w*|баз\w{0,3} даних|data base)\b", raw):
        result.add("database")
    if re.search(r"\b(?:one|одн[оауіе]?|один|1)\b.{0,90}\b(?:two|два|две|дві|2)\b", raw):
        result.add("duplicate")
    if re.search(r"\b(?:два раза|2 раза|два рази|two times)\b", raw):
        result.add("duplicate")
    if "seat" in result and ("order" in result or "duplicate" in result and "click" in result):
        result.add("ticket")
    return result


# An explicitly lasting answer-style preference can apply across topics. Other
# preferences (framework, provider, etc.) still require a topical match.
REPLY_STYLE = re.compile(
    r"(?i)^(?:(?:я хочу,? чтобы ты )?(?:всегда отвечай|отвечай мне)|завжди відповідай|"
    r"(?:всегда|завжди) пиши (?:мне |мені )?(?:по-|на (?:русском|английском|украинском)|"
    r"українською|англійською|кратко|коротко|подробно|лаконічно|стисло)|"
    r"(?:i want you to )?always (?:answer|reply)|"
    r"(?=.*\b(?:ответ\w*|відповід\w*|replies|answers|responses)\b)"
    r"(?=.*\b(?:коротк\w*|кратк\w*|стисл\w*|лакон\w*|подробн\w*|детальн\w*|concise|short|detailed|brief)\b)"
    r"(?:я предпочитаю|мне (?:удобнее|нравится)|я люблю|я віддаю перевагу|мені (?:подобається|зручніше)|i prefer|i like))\b")


def for_turn(records, query):
    matches = ranked(records, query)
    if not query.strip():
        return matches
    preference = max((r for r in records if r["body"]["kind"] == "preference"
                      and REPLY_STYLE.search(r["body"]["content"]) and r.get("unhelpful", 0) <= r.get("helpful", 0)),
                     key=lambda row: (row["saved_at"], row["id"]), default=None)
    if preference is not None:
        # Never select two conflicting durable styles. Leave stronger topical
        # matches first and spend at most one spare slot on the latest style.
        matches = [m for m in matches if not (m["body"]["kind"] == "preference"
                   and REPLY_STYLE.search(m["body"]["content"]))]
        matches.append(preference)
    return matches


def ranked(records, query):
    if not records:
        return []
    required = qualifiers(query)
    terms = concepts(query)
    if not terms and not required[0]:
        return []
    vector = encode(query)
    candidates = []
    for row in in_subject(records, query):
        content = row["body"]["content"]
        text = row.get("search_text", content)
        available = qualifiers(content, document=True)
        if any(wanted and not wanted & found for wanted, found in zip(required, available)):
            continue
        other = concepts(text)
        overlap = terms & other
        if "subscription" in overlap and ("click" in terms) != ("click" in other):
            overlap.discard("subscription")
        literal = {"literal:" + name for name in required[0] & available[0]}
        if not literal and terms & SUBJECTS and other & SUBJECTS and not overlap & SUBJECTS:
            continue
        sim = cosine(vector, encode(text))
        exact = overlap | literal
        distinct = exact - WEAK
        # Shared symptoms (a reset after restart, a slow operation) do not by
        # themselves identify what was lost or which operation needs repair.
        if not distinct and other & SUBJECTS and terms - WEAK and sim < .48:
            continue
        # Generic verbs and shared UI nouns are weak evidence even in a tiny store.
        lexical = bool(distinct or (len(exact) >= 2 and (sim >= .28 or terms <= other))
                       or (exact and (terms <= other or sim >= .46)))
        semantic = (sim >= .48 and len(terms) >= 2 and len(other) >= 2
                    and not (terms & SUBJECTS and not overlap & SUBJECTS and sim < .57))
        if (exact == {"ticket"} and "duplicate" in other and "click" in other
                and not terms & {"duplicate", "click", "add", "order"} and len(terms) > 1 and sim < .44):
            continue
        if lexical or semantic:
            candidates.append((exact, sim, row))
    strong = set().union(*(terms for terms, _, _ in candidates if len(terms) > 1))
    candidates = [(matches, sim, row) for matches, sim, row in candidates
                  if len(matches) != 1 or not matches & strong]
    frequency = Counter(t for matches, _, _ in candidates for t in matches)

    def score(item):
        matches, sim, row = item
        rare = sum(1 / frequency[t] for t in sorted(matches))
        # Feedback influences ordering only after the relevance gate. A record
        # cannot earn a match by being popular or recently used.
        relevance = (len(matches) + .5 * rare + max(0, sim) * 1.6
                     + (1.2 if not matches else 0.) + row.get("quality", 0.))
        return (round(relevance, 6), row["saved_at"], row["id"])

    return [row for _, _, row in sorted(candidates, key=score, reverse=True)]
