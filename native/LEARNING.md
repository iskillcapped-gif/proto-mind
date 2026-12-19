# Память и опыт проекта · 0.86.0

[English](#project-memory-and-experience)

Открой **Настройки → Память** в нужном окне. Сверху выбирается режим для
новых сообщений во всех окнах. Ниже показана папка текущего чата и её записи.

- **Автоматически**. После завершения задачи ПМ сам сохраняет подходящие
  предпочтения, решения, ограничения и выводы. Запросы на подтверждение
  записи в память не появляются.
- **Под контролем**. Под ответом появляется кнопка **Проверить для памяти**,
  когда есть что предложить. Отметь нужные записи и нажми **Сохранить выбранное**.
  Предложение можно закрыть. Это начальный режим нового профиля.

На Mac в настройках запроса можно отдельно выключить обучение, подбор
воспоминаний и навыков для этого чата. На Windows эти переключатели находятся
в настройках памяти и действуют на профиль. Выбранный режим не меняет
разрешения модели. Для применения исправлений из Show Me по-прежнему
нужно проверить и применить изменения.

## Как проверить за минуту

1. Включи **Автоматически**. Выбери папку проекта и отправь сообщение
   «Вывод на будущее: при двойном добавлении билетов проверяй повторную подписку на событие клика».
2. После ответа открой другой чат с той же папкой, при желании с другой моделью.
   Включи автоподбор и введи «Одно нажатие удваивает количество мест в заказе».
   На Mac запись можно увидеть в **Контексте запроса** ещё до отправки.
3. В **Настройки → Память** раскрой запись. Отметь **Устарело**.
   В новом запросе она больше не подбирается. Её можно вернуть из скрытых записей.
   История уже отправленных сообщений остаётся у соответствующего провайдера.

## Почему ПМ так решил?

Если к запросу были добавлены записи памяти, под ответом есть **Почему ПМ так
решил?**. Здесь видны источники, доступные модели. **В запросе** означает,
что запись действительно вошла в контекст. **Раньше** показывает, что было
до неё. Кнопка **К сообщению** открывает исходную реплику. У ручной заметки
может быть только указанное автором основание.

Попробуй три чата в одной папке с включённым автоподбором.

1. В первом напиши «Мы решили использовать евро для сметы проекта Northstar».
2. Во втором — «Мы решили использовать доллары для сметы проекта Northstar вместо евро».
3. В третьем спроси «В какой валюте составлять смету проекта Northstar?».
   В запрос войдёт версия с долларами. Прежнюю можно открыть из ответа или
   в **Настройки → Память → История**.

Для автоматической замены ПМ ищет прямую ссылку на один прежний вариант
с той же областью действия. Он бережно сохраняет ручные записи и решения,
которые ты одобрил при проверке. В режиме **Под контролем** перед заменой
виден прежний вариант. Формулировка «только для этого счёта» оставит разовое
исключение в истории. Неоднозначность лучше снять точной формулировкой или
отметкой **Устарело**. Скрытие последней версии не возвращает старое правило.

**Гипотеза ПМ** связывает сообщения из разных чатов. Так рядом с обсуждением
локальной модели может появиться упоминание твоего компьютера. Его совместимость
ещё предстоит проверить. Скрытые, удалённые и заменённые источники перестают
поддерживать такую связь при следующем подборе.

## Как найти причину

В автоматическом режиме включи **Искать причины в прошлых чатах**. Спроси
«Почему смета Northstar в долларах?» или введи тему в разделе **История**.
Поиск может найти короткую реплику пользователя, даже если она не стала
отдельной записью. Для этого у исходной задачи должны были быть включены
обучение и поиск в автоматическом режиме. Старые чаты без такой отметки
сохраняют прежние записи без разбора всей переписки задним числом.

ПМ рассматривает до 256 недавних завершённых задач в этой папке. В обычном
запросе максимум три записи, включая до двух фрагментов истории по явному
вопросу. Фрагмент содержит до 360 знаков. Текст с запретом на запоминание,
делегированные задачи и сообщения с вложениями для такого поиска пропускаются.
Если отключить поиск или выбрать **Под контролем**, в истории останутся
сохранённые записи. Уже отправленные модели сообщения останутся у провайдера.

## Что запоминается

ПМ анализирует новые сообщения и завершённые задачи локально. Он узнаёт
обычные формулировки, например «Мы решили…», «Я предпочитаю…», «Договорились…».
Можно прямо сказать «Запомни…» или «Не запоминай…». Не каждое сообщение
подходит для сохранения. Подбор опирается на слова, смысл и оценки. Точные
названия файлов, технологий и окружений помогают отсеять похожие чужие решения.

Для исправления ПМ может выделить симптом, причину, неудачную попытку, решение,
проверку и границы применения. Если информации мало, ПМ может пропустить запись.
Гипотеза модели помечается отдельно. Результат проверки, увиденный в журнале,
означает успешный код завершения команды после изменения файлов. Сама причина
ещё может потребовать проверки. Если последняя проверка упала, ПМ пропускает решение.
Сохранённая автоматически гипотеза может стать навыком, если в другой задаче
совпали все детали и появилась успешная проверка. Устаревшие и скрытые записи
при этом не возвращаются. Проверенный приём хранится как подсказка для
следующих похожих задач. Он не запускает команды самостоятельно.

Разбор записи без исправления не создаёт урок. Для Show Me ПМ ждёт переноса
просмотренного патча. При расхождении с зафиксированными файлами прежний
результат проверки не переносится. В хранилище опыта попадают краткий вывод
и сведения об источнике без видео, звуковой дорожки и содержимого патча.

**Помогло** и **Не помогло** влияют на приоритет подходящих записей.
Когда отрицательных оценок на две больше, запись скрывается. В автоматическом
режиме можно написать «Эта подсказка помогла», «Эта подсказка не помогла» или
«Эта заметка устарела» сразу после ответа с одной автоматически подобранной
записью. При нескольких записях используй кнопки у конкретной записи.
Частое попадание в контекст само по себе не делает запись полезной.

## Границы

Записи хранятся на устройстве в профиле ПМ. Codex, Claude, API, Ollama и агенты
ACP могут получать выбранные записи вместе с обычным запросом. В одном проекте
смена модели сохраняет доступ к опыту. Разные локальные профили подключения
Codex имеют отдельные журналы обучения, даже с общей папкой. Замена логина
внутри одного подключения не создаёт отдельный профиль. Созданные вручную
заметки проекта остаются общими. Связанные рабочие копии Git используют
сохранённые записи основного проекта. Для поиска реплик нужна та же папка.
В чатах без проекта сохраняются только предпочтения.

Обучение не меняет веса моделей. ПМ не отправляет отдельный платный запрос
для сохранения или поиска в памяти. Подставленный текст занимает часть
контекста основного запроса. Фильтры отсеивают распространённые секреты и
чужие инструкции, но могут ошибаться. Для чувствительного обсуждения заранее
отключи обучение и подбор. Скрытие записи меняет будущий подбор и сохраняет
историю. Полная приватная резервная копия включает записи и оценки.

# Project memory and experience

Open **Settings → Memory** in the relevant window. The mode applies to new
messages in all windows. The library below it follows the current project.

- **Automatic** saves eligible preferences, decisions, constraints and lessons
  after a completed turn. No save confirmation is required.
- **Review first** is the initial mode. Use **Review for memory** under a reply
  to choose entries, then **Save selection**. Dismiss the offer to skip it.

On macOS, use the composer options to control learning, recall and skill matching
per chat. On Windows, the switches in Memory settings apply to the profile.
Changing mode does not give an assistant additional access.

## Why did PM suggest this?

Open the control below a reply that used memory. **Included** identifies what
the model received. **Earlier** shows a previous version for comparison.
**Open message** jumps to the source when available. This is a record of context
shared with the model. It cannot establish how much a model relied on each item.

Try “We decided to use euros for Northstar estimates” in one chat and “We decided
to use dollars instead of euros for Northstar estimates” in another. In Automatic
mode a new question about Northstar estimates gets the dollar decision. You
can still find the euro decision under **Settings → Memory → History**. A change
“just this once” stays in history. PM requires an explicit, unique predecessor
in the same scope. It protects manual and reviewed decisions from automatic edits.
Review first shows a proposed replacement before you save it. When two options
are unclear, clarify the choice or mark a record **Outdated**.

**PM hypothesis** highlights possible connections across chats. An earlier
hardware description may be relevant to choosing a local model. That alone
cannot establish compatibility. Hiding, replacing or removing a source invalidates
its connection on the next lookup.

**Look up reasons in past chats** in Automatic mode lets a question about past
decisions or a History search find short statements from the same folder. Only
eligible direct turns originally recorded with automatic learning and lookup
enabled can contribute unsaved excerpts. Turning off lookup or switching to
Review first limits search to saved records. The local search examines up to
256 recent eligible turns. A request can include up to three records total, of
which up to two may be historical. An unsaved excerpt has at most 360 characters.

Try sending “Lesson learned: when one click adds two tickets, check for duplicate
click handlers.” After the answer, open a new chat in the same project. With
recall enabled, ask about “One click adds two seats to my cart.” Inspect the
context before sending on Mac. Mark the entry **Outdated** to exclude it from
future selection. You can restore it later.

PM identifies recurring statements and repair details locally. It can retain
the symptom, cause, failed approach, solution, check and applicability limits
when available. Hypotheses and observed checks are labeled separately. A test
exiting successfully does not prove the diagnosis. A failed check blocks capture of
the claimed fix until a successful retest. If the exact same active lesson later
acquires test evidence in Automatic mode, PM can promote it to a skill while
preserving the original entry in the journal. Learned procedures are
advisory. For Show Me repairs, PM waits for you to apply a reviewed patch.
The learning journal excludes media bytes and patch contents.

Rate a memory with **Helpful** or **Unhelpful**. Two more negative than positive
ratings hide it. In Automatic mode, “This hint helped”, “This hint didn't help”
or “This note is outdated” can rate a single automatically recalled item in the
immediately preceding answer. Ambiguous feedback is ignored.

Memories stay in the local profile. Chats using the same project, including
linked Git worktrees, share saved experience within a local Codex account slot.
Separate slots isolate learned entries and chat excerpts. Switching credentials
inside a slot does not create a separate slot. Manually authored project notes
stay shared. Unfiled chats share only preferences. With recall enabled, Codex,
Claude, API, Ollama and ACP agents receive selected items with a normal request. These
items use context tokens. Matching and learning do not invoke a separate paid
model or update model weights. Filters cannot catch every sensitive phrase.
Turn off capture and recall for private discussions. Hiding a note preserves
history and cannot retract earlier messages. Full private backups include the
learning journal and ratings.
