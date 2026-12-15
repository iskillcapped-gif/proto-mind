# Задачи и контекст · Tasks and context

Proto-Mind 0.80.0 · локальная сборка для macOS и исходники Windows Preview · [English](#english)

На Mac открой **«Задачи и контекст»** между настройками ввода и выбором доступа.
Сначала там значок списка. Когда Codex сообщит размер контекста, появится кольцо
с процентом. Во время работы можно также нажать **«Ход работы»** над полем ввода.
В каждом окне кнопка относится к тому чату, в котором её нажали.

## Как попробовать за один диалог

1. Выбери Codex, папку тестового проекта и **«Работать в проекте»**. Начни с Sol
   и дай задачу в несколько шагов, например «Составь список экранов приложения,
   запиши его в screens.md, затем проверь названия по исходникам».
2. Пока Codex работает, открой **«Ход работы» → «До конца ответа»**. Выбери Astra
   и усилие, нажми **«Переключить со следующего шага»**. Строка «CLI принял»
   означает подтверждение настройки. Уже отправленный запрос продолжится.
   Если шаг оказался последним, Astra не потребуется. Новое сообщение снова
   пойдёт на Sol. Набор доступных моделей и усилий зависит от аккаунта.
3. Введи «Проверь список ещё и по тестам» и нажми **«Следом»**. В очереди можно
   менять текст и порядок, удалить пункт или поставить очередь на паузу.
   Return отправляет уточнение в текущий ход, если провайдер это поддерживает.
   Уточнение появляется в ленте в момент отправки. Действия до и после него
   остаются отдельными группами. Статус доставки обновляется на самом сообщении.
   **«Спросить отдельно»** создаёт ещё один запрос без изменения основного задания.
4. Открой файл в соседней панели. При сохранении обновится просмотр. Если в
   черновике уже была другая версия вложения, сравни версии перед заменой.
   При поиске по файлам можно опускать буквы, сохраняя их порядок.
5. Под готовым ответом нажми **«…»** и выбери продолжение в боковом окне.
   Используй исходный аккаунт Codex и тот же режим доступа. Ветка получит
   историю до этого сообщения включительно. Авторизовать правки в новом окне
   нужно отдельно. В списке чатов ветка появится после первой отправки.

## Что важно знать

- **Файлы.** Обычная ветка использует те же файлы. Вариант с Git создаёт
  отдельную рабочую копию от текущего коммита HEAD. Незакоммиченные правки
  остаются в исходной папке. Это не снимок файлов на дату ответа.
- **Очередь.** Для всех провайдеров, до 32 текстовых задач в чате. Вложения,
  команды ядра и специальные задания отправляй вручную. После остановки, сбоя,
  перезапуска или смены условий проверь оставшиеся пункты и нажми «Продолжить».
  Уже отправленное задание автоматически не повторяется.
- **Восстановление.** После прерывания нажми «Проверить, сохранился ли ответ».
  PM сверит запись запуска, аккаунт, папку, режим, сессию и текст запроса.
  Он может вернуть финальный текст завершённого хода Codex. Проверка не
  вызывает модель повторно. Состояние файлов проверяй отдельно. Старые чаты
  без привязки хода и удалённая история Codex могут не дать результата.
- **Контекст.** Кольцо показывает примерную заполненность окна последнего шага.
  Остаток подписки смотри в «Меню». «Сжать сейчас» оставляет переписку в PM.
  После сжатия новый замер появится со следующим ответом.
- **Цель.** Задай её после ответа Codex. PM добавляет цель к следующим
  сообщениям и считает примерный расход токенов и время работы. После ответа,
  достигшего порога, PM приостановит очередь. Указанная сумма может быть
  превышена за один ход. Цель сама не запускает дополнительные ходы.
- **Лимиты.** Вопрос по ходу, ревью незакоммиченных изменений Git и ручное
  сжатие расходуют лимит. Запускай их по необходимости. Данные о фоновых
  терминалах и нагрузке процессов Codex считываются локально. PM показывает
  процессы CLI отдельно от списка команд и не измеряет всю нагрузку компьютера.
- **Доступ.** В режиме проекта Codex может читать файлы и выполнять команды.
  Запись по умолчанию ограничена проектом, сеть для команд закрыта политикой
  Codex. Режим не даёт управления экраном. Запрос на расширение прав действует
  на одну операцию. Проверь всю команду и путь до одобрения. Остановка не
  откатывает изменения. На Windows правки и ревью требуют готовой песочницы,
  возможности изоляции зависят от системы и конфигурации Codex.
- **Передача.** Для сообщения от другого помощника PM передаёт Codex имя
  отправителя и результат инструмента. Действуют права принимающего чата.
  При занятом Codex дождись завершения перед передачей.

## English

Open **Tasks and context** in the composer of the originating window. During
a Codex task, select **Task controls → For this reply**, pick a compatible model
and effort, then switch from the next step. The CLI acknowledgement confirms
the setting. A reply with no further step may finish on the initial model.
The next message uses your saved selection.

- Press Return to steer a supported turn. Corrections stay between the
  preceding and subsequent actions, even if delivery takes time.
  Choose **Queue next** to send a
  separate text task after success. Each chat can hold up to 32 messages across
  providers. Check the queue and resume manually after a stop, failure,
  restart or access change. Failed tasks are never replayed automatically.
- A separate question, manual compaction and manual Git review each use
  quota. Separate questions leave the transcript unchanged. The context ring
  estimates the last step's occupancy. The goal budget pauses queued work
  after a turn and can overshoot. A goal alone starts no additional turns.
- Use the reply menu to branch through a particular Codex turn on the same
  account and in the same mode. Grant access separately. Share files or start
  a Git worktree at the current HEAD without uncommitted edits. A saved reply
  check can recover a completed turn's final text without another model request.
  Verify file changes separately. Both actions require exact turn records.
- **Work in project** allows commands and project edits without PM desktop
  control. Command networking is disabled by policy by default. Review the
  complete request before approving a one-time exception. Reads may extend
  beyond the project. Stop does not undo edits. On Windows, sandbox readiness
  and isolation depend on the host and Codex configuration.
- Search by ordered letters, compare refreshed previews before replacing a
  draft attachment, and inspect local Codex process statistics. Commands and
  measured processes are separate lists. Delegated agent messages arrive as
  tool output and carry no additional permissions.

[Codex App Server](https://learn.chatgpt.com/docs/app-server) · [Windows sandbox](https://learn.chatgpt.com/docs/windows/windows-sandbox) · [Engineering map](ENGINEERING.md)
