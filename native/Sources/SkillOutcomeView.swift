import SwiftUI

struct SkillOutcomeView: View {
    @ObservedObject var model: SkillOutcomeModel
    @State private var token = ""
    @State private var acknowledgement = false

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                PanelHeading(title: L10n.pick("Как сработал навык?", "How did the skill perform?"), symbol: "checklist",
                             subtitle: L10n.pick("Добавьте своё наблюдение к истории навыка.", "Add your observation to this skill’s history."), compact: true)
                Spacer()
                if model.loading || model.committing { ProgressView().controlSize(.small) }
                Button { Task { await model.refresh() } } label: { Image(systemName: "arrow.clockwise") }.buttonStyle(.nativeHover).accessibilityLabel(L10n.text("Обновить"))
                    .disabled(model.locked).help(L10n.text("Обновить условия и квитанции; сбросить старое подтверждение"))
                PanelDismissButton { model.close() }
                    .disabled(model.committing).keyboardShortcut(.cancelAction)
            }.buttonStyle(.nativeHover).padding(.horizontal, 20).padding(.vertical, 16)
            Divider()
            ScrollViewReader { scroll in
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        if let error = model.error {
                            Label(error, systemImage: "exclamationmark.triangle").font(.callout).foregroundStyle(.orange).textSelection(.enabled).outcomeCard()
                        }
                        if let report = model.report {
                            conditions(report)
                            if report.sourceEligible { form(report) }
                            if let preview = model.preview { confirmation(preview).id("outcome-confirmation") }
                            if !report.receipts.isEmpty {
                                HStack {
                                    Text(L10n.text("Записи этого навыка в текущем диалоге")).font(.headline)
                                    Spacer()
                                    Button(L10n.text("Открыть результаты")) { Task { await model.openEvidence() } }.disabled(model.locked)
                                }
                                ForEach(report.receipts) { receipt in receiptCard(receipt) }
                            }
                            DisclosureGroup(L10n.text("Условия, источники и ограничения")) {
                                VStack(alignment: .leading, spacing: 8) {
                                    ForEach(Array(report.reasons.enumerated()), id: \.offset) { _, reason in
                                        Text(reason).font(.caption).foregroundStyle(.orange).textSelection(.enabled)
                                    }
                                    ForEach(report.storeHashes.keys.sorted(), id: \.self) { key in detail(key, report.storeHashes[key] ?? "") }
                                    Text(L10n.text("Навыки и уроки пока общие для проектов. Рабочая папка привязывает подтверждение, но не создаёт изоляцию библиотеки."))
                                        .font(.caption).foregroundStyle(.secondary)
                                }.padding(.top, 10)
                            }.outcomeCard()
                        } else if model.loading {
                            Text(L10n.text("Проверяем навык, источник и разрешение текущего диалога…")).foregroundStyle(.secondary)
                        }
                        Text(L10n.text("Без LLM, выполнения процедуры, записи файлов, изменения uses, автоматического обучения, архивации и восстановления. Context Injection и права инструментов не меняются."))
                            .font(.caption).foregroundStyle(.secondary)
                    }.padding(22)
                }
                .onChange(of: model.preview?.previewFingerprint) { _, value in
                    token = ""; acknowledgement = false
                    if value != nil { scroll.scrollTo("outcome-confirmation", anchor: .top) }
                }
            }
        }.workspacePageSize(width: 850, height: 720).buttonStyle(.nativeHover).workspaceDismissDisabled(model.committing)
    }

    private func conditions(_ report: NativeSkillOutcomeReview) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(report.name.isEmpty ? L10n.text("Навык недоступен") : report.name).font(.title3.weight(.semibold))
                Spacer()
                Text(report.captureAvailable ? L10n.text("Можно подготовить запись") : L10n.text("Запись пока недоступна")).font(.caption).foregroundStyle(.secondary)
            }
            Text(L10n.text("Фиксируется уже выполненное вами ручное использование. После отдельного подтверждения ядро добавит четыре связанных события и одну квитанцию только в оперативную память. Они исчезнут при перезапуске."))
                .font(.callout).foregroundStyle(.secondary)
            Text(L10n.format("Событий: \(report.eventCount)/\(report.eventLimit) · Квитанций: \(report.receiptCount)/\(report.receiptLimit)"))
                .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            if !report.sourceEligible {
                Label(L10n.text("Нужен активный навык с проверенным происхождением. Для архивных, восстановленных и неподтверждённых записей этот путь недоступен."), systemImage: "hand.raised")
                    .font(.callout).foregroundStyle(.orange)
            }
            if !report.contextInjectionDisabled {
                Label(L10n.text("Отключённый Context Injection не подтверждён. Настройка не будет изменена автоматически."), systemImage: "lock.shield")
                    .font(.callout).foregroundStyle(.orange)
            }
            if report.pilotState != "consented" {
                Label(L10n.text("Сначала нужно отдельное согласие на сбор опыта в этом диалоге"), systemImage: "hand.raised").font(.callout.weight(.medium))
                Text(report.pilotState == "stopped" || report.pilotState == "expired"
                     ? L10n.text("Сбор опыта остановлен для этой сессии ядра. Открытие формы его не возобновляет.")
                     : L10n.text("В Workshop подготовьте /experience preview, отправьте команду вручную и подтвердите показанную сессионную фразу. Это существующее согласие также разрешает ограниченный сбор обычных ходов диалога, не только этой записи."))
                    .font(.caption).foregroundStyle(.secondary)
                Button(L10n.text("Открыть Workshop для настройки согласия")) { model.openConsentHelp() }
                    .buttonStyle(.bordered).nativeHoverSurface().disabled(model.locked)
                Text(L10n.text("Только откроется экран. Команды не выполняются, несохранённая форма результата будет закрыта."))
                    .font(.caption).foregroundStyle(.secondary)
            }
            if report.changedSinceSelection {
                Label(L10n.text("Библиотека изменилась после выбора. Предпросмотр использует свежие данные."), systemImage: "arrow.clockwise")
                    .font(.caption).foregroundStyle(.orange)
            }
            detail("Skill ID", model.scope.skillID)
        }.outcomeCard()
    }

    private func form(_ report: NativeSkillOutcomeReview) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(L10n.text("Что произошло при ручном использовании?")).font(.headline)
            Picker(L10n.text("Результат"), selection: $model.outcome) {
                Text(L10n.text("Успех")).tag("success")
                Text(L10n.text("Ошибка или исправление")).tag("failure")
            }.pickerStyle(.segmented).disabled(model.locked)
            Text(L10n.text("Кратко: что ожидалось, что вы сделали и что наблюдали. Не добавляйте пароли или токены; встроенное скрытие секретов не гарантирует распознавание всех форматов."))
                .font(.caption).foregroundStyle(.secondary)
            TextEditor(text: $model.evidence).font(.system(size: 13)).scrollContentBackground(.hidden)
                .padding(8).frame(height: 110).background(Color.primary.opacity(0.035), in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.12), lineWidth: 1))
                .accessibilityLabel(L10n.text("Описание ручного результата")).disabled(model.locked)
            HStack {
                Text(L10n.format("\(model.evidence.unicodeScalars.count)/800 символов")).font(.caption)
                    .foregroundStyle(model.evidence.unicodeScalars.count > 800 ? .red : .secondary)
                Spacer()
                Button(L10n.text("Проверить перед записью…")) { Task { await model.prepare() } }
                    .buttonStyle(.bordered).nativeHoverSurface()
                    .disabled(model.locked || !report.captureAvailable || !model.selection.complete)
            }
            Text(L10n.text("Редактирование и предпросмотр не создают события. Исправление описывается как ручной неуспех; навык от этого не меняется."))
                .font(.caption).foregroundStyle(.secondary)
        }.outcomeCard()
    }

    private func confirmation(_ preview: NativeSkillOutcomePreview) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(L10n.text("Подтверждение одной записи опыта"), systemImage: preview.ready ? "checkmark.shield" : "hand.raised").font(.headline)
            if preview.ready {
                Text(preview.outcome == "success" ? L10n.text("Успех, сообщённый оператором") : L10n.text("Ошибка / исправление, сообщённые оператором")).font(.callout.weight(.semibold))
                Text(preview.evidencePreview).font(.callout).textSelection(.enabled)
                Text(L10n.text("Краткий текст после обработки ядром, до 160 символов. Полная обработанная формулировка связана SHA-256; исходный текст не пишется в файлы."))
                    .font(.caption).foregroundStyle(.secondary)
                detail(L10n.text("Fingerprint описания"), preview.evidenceFingerprint)
                detail(L10n.text("Введите точную фразу"), preview.confirmationToken)
                TextField("CONFIRM-SKILL-OUTCOME-…", text: $token).textFieldStyle(.roundedBorder).font(.body.monospaced())
                    .autocorrectionDisabled().disabled(model.locked)
                Toggle(L10n.text("Это мой ручной результат, не проверка Proto-Mind; запись только до перезапуска ядра"), isOn: $acknowledgement)
                    .toggleStyle(.checkbox).disabled(model.locked)
                HStack {
                    Button(L10n.text("Записать ручной результат")) { Task { await model.confirm(token: token, acknowledgement: acknowledgement) } }
                        .buttonStyle(.borderedProminent).nativeHoverSurface()
                        .disabled(model.locked || !preview.accepts(token: token, acknowledgement: acknowledgement))
                    Button(L10n.text("Отмена")) { model.invalidate() }.disabled(model.locked)
                }
            } else {
                Text(L10n.text("Запись отказана. Проверьте причину, не повторяйте автоматически.")).font(.callout).foregroundStyle(.orange)
                ForEach(Array(preview.reasons.enumerated()), id: \.offset) { _, reason in Text(reason).font(.caption).textSelection(.enabled) }
            }
        }.outcomeCard().overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.accentColor.opacity(0.4), lineWidth: 1))
    }

    private func receiptCard(_ receipt: NativeSkillOutcomeReceipt) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            Label(receipt.outcome == "success" ? L10n.text("Оператор сообщил об успехе") : L10n.text("Оператор сообщил об ошибке / исправлении"), systemImage: "doc.text")
                .font(.headline)
            Text(receipt.evidencePreview).font(.callout).textSelection(.enabled)
            Text(L10n.format("\(receipt.createdAt) · Проверка связности квитанции: \(receipt.verificationStatus)")).font(.caption).foregroundStyle(.secondary)
            Text(L10n.text("Результат записан в текущем процессе. Это не независимая проверка качества и не решение об обучении."))
                .font(.caption).foregroundStyle(.secondary)
            DisclosureGroup(L10n.text("Квитанция и ссылки на события")) {
                VStack(alignment: .leading, spacing: 8) {
                    detail("Receipt ID", receipt.id)
                    detail("Receipt SHA-256", receipt.receiptHash)
                    detail(L10n.text("Сессия опыта"), receipt.sessionId)
                    ForEach(receipt.eventIds, id: \.self) { detail(L10n.text("Событие"), $0) }
                }.padding(.top, 8)
            }
        }.outcomeCard()
    }

    private func detail(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(value).font(.system(size: 11, design: .monospaced)).textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

private extension View {
    func outcomeCard() -> some View {
        padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.primary.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
    }
}
