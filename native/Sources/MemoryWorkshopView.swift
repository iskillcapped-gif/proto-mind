import SwiftUI

struct MemoryWorkshopView: View {
    @ObservedObject var model: AppModel

    var body: some View {
        Group {
            if model.learningCandidateID != nil {
                LearningReviewView(model: model)
            } else {
                workshop
            }
        }
        .workspacePageSize(width: 860, height: 700)
        .workspaceDismissDisabled(model.committingLearningReview)
        .task { if model.memoryWorkshop == nil { await model.refreshMemoryWorkshop() } }
    }

    private var workshop: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                PanelHeading(title: L10n.pick("Мастерская памяти", "Memory workshop"), symbol: "sparkles.rectangle.stack",
                             subtitle: L10n.pick("Выберите, какой опыт стоит сохранить как урок.", "Choose which experiences to keep as lessons."), compact: true)
                Spacer()
                Button { Task { await model.refreshMemoryWorkshop() } } label: { Image(systemName: "arrow.clockwise") }.buttonStyle(.nativeHover).accessibilityLabel(L10n.text("Обновить"))
                    .disabled(model.busy || model.loadingMemoryWorkshop)
                PanelDismissButton { model.showMemoryWorkshop = false }
                    .keyboardShortcut(.cancelAction)
            }.buttonStyle(.nativeHover).padding(.horizontal, 20).padding(.vertical, 16)
            Divider()

            if model.loadingMemoryWorkshop && model.memoryWorkshop == nil {
                VStack(spacing: 12) {
                    ProgressView()
                    Text(L10n.pick("Загружаю опыт текущего сеанса…", "Loading experiences from this session…"))
                        .font(.caption).foregroundStyle(.secondary)
                }.frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let error = model.memoryWorkshopError {
                empty(L10n.text("Workshop недоступен"), error, icon: "exclamationmark.triangle")
            } else if let report = model.memoryWorkshop {
                reportView(report)
            } else {
                empty(L10n.text("Нет отчёта"), L10n.text("Обновите Workshop. Это не создаст pilot или consent."), icon: "tray")
            }
        }
    }

    private func reportView(_ report: NativeMemoryWorkshop) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack(spacing: 12) {
                    stat(L10n.text("Состояние"), report.status)
                    stat(L10n.text("Эпизоды"), "\(report.episodeCount)")
                    stat(L10n.text("Кандидаты"), "\(report.candidateCount)")
                    stat("Pilot", report.pilotState)
                }

                VStack(alignment: .leading, spacing: 9) {
                    Label(L10n.pick("Как работает сохранение", "How saving works"), systemImage: "lock.shield").font(.headline)
                    Text(report.notice).foregroundStyle(.secondary)
                    Label(L10n.pick("Сохранение только по вашему решению", "You decide what to save"), systemImage: "hand.raised")
                        .font(.callout.weight(.medium))
                    Text(L10n.text("Просмотр не меняет память. Сохранение урока доступно только в отдельном разборе с явным подтверждением каждого шага."))
                        .font(.caption).foregroundStyle(.secondary)
                }.card()

                VStack(alignment: .leading, spacing: 9) {
                    Label(L10n.text("Область памяти"), systemImage: "folder.badge.questionmark").font(.headline)
                    Text(report.scope.explanation).foregroundStyle(.secondary)
                    if report.scope.workspaceSelected {
                        value(L10n.text("Текущая рабочая папка"), report.scope.workspacePath)
                        value("Workspace identity", report.scope.workspaceIdentityHash)
                    } else {
                        Text(L10n.text("Рабочая папка не выбрана для этого диалога.")).font(.callout).foregroundStyle(.secondary)
                    }
                    Label(L10n.pick("Здесь могут быть сведения из других проектов", "This view can include information from other projects"), systemImage: "exclamationmark.triangle")
                        .font(.callout.weight(.medium)).foregroundStyle(.orange)
                }.card()

                if report.candidates.isEmpty {
                    VStack(alignment: .leading, spacing: 11) {
                        Text(report.pilotPresent ? L10n.text("Кандидатов пока нет") : L10n.pick("Сбор наблюдений ещё не запускался", "Observation capture has not started"))
                            .font(.headline)
                        Text(report.pilotPresent
                             ? L10n.text("Чистый turn не превращается в урок автоматически. Кандидаты появляются только из correction/reflection/grounding evidence.")
                             : L10n.text("Сначала можно вручную запросить одноразовую consent-фразу. Workshop сам её не создаёт и ничего не включает."))
                            .foregroundStyle(.secondary)
                        Button(L10n.text("Подготовить /experience preview")) {
                            model.prepareMemoryWorkshopCommand(report.commands.startPreview)
                        }.buttonStyle(.borderedProminent).nativeHoverSurface()
                    }.card()
                } else {
                    Text(L10n.pick("На рассмотрении", "For review")).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                    ForEach(report.candidates) { candidate in candidateCard(candidate) }
                }

                if !report.issues.isEmpty || !report.warnings.isEmpty {
                    VStack(alignment: .leading, spacing: 7) {
                        Label(L10n.text("Диагностика"), systemImage: "stethoscope").font(.headline)
                        ForEach(Array((report.issues + report.warnings).enumerated()), id: \.offset) { _, finding in
                            Text(finding).font(.caption).foregroundStyle(report.issues.isEmpty ? .orange : .red)
                        }
                    }.card()
                }

                HStack {
                    Button(L10n.text("Подготовить status")) { model.prepareMemoryWorkshopCommand(report.commands.status) }
                    Button(L10n.text("Подготовить learning doctor")) { model.prepareMemoryWorkshopCommand(report.commands.learningDoctor) }
                    Spacer()
                    Text(L10n.text("Команда только помещается в поле ввода.")).font(.caption).foregroundStyle(.tertiary)
                }
            }.padding(22)
        }
    }

    private func candidateCard(_ candidate: NativeMemoryWorkshopCandidate) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(candidate.reviewStatus).font(.caption.weight(.semibold)).foregroundStyle(.orange)
                Spacer()
                Text(candidate.decision).font(.caption).foregroundStyle(.secondary)
            }
            Text(candidate.text).font(.body).textSelection(.enabled)
            Text(candidate.rationale).font(.callout).foregroundStyle(.secondary)
            value("Candidate ID", candidate.id)
            value("Evidence", candidate.evidenceEventIds.joined(separator: " · "))
            value("Sources", candidate.sourceKinds.joined(separator: " · "))
            HStack {
                Button(L10n.text("Разобрать урок")) {
                    Task { await model.openLearningReview(candidateID: candidate.id) }
                }.buttonStyle(.borderedProminent).nativeHoverSurface()
                Button(L10n.pick("Посмотреть основания", "Preview evidence")) {
                    model.prepareMemoryWorkshopCommand(candidate.previewCommand)
                }
                Spacer()
                Text(L10n.pick("Автоматическое сохранение выключено", "Automatic saving is off")).font(.caption).foregroundStyle(.tertiary)
            }
        }.card()
    }

    private func stat(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.caption).foregroundStyle(.secondary)
            Text(value).font(.system(size: 14, weight: .semibold, design: .rounded)).lineLimit(1)
        }.padding(12).frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.primary.opacity(0.035), in: RoundedRectangle(cornerRadius: 10))
    }

    private func value(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.caption).foregroundStyle(.secondary)
            Text(value.isEmpty ? L10n.text("не указано") : value).font(.system(size: 10, design: .monospaced))
                .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func empty(_ title: String, _ detail: String, icon: String) -> some View {
        VStack(spacing: 12) {
            Image(systemName: icon).font(.system(size: 30, weight: .light)).foregroundStyle(.secondary)
            Text(title).font(.title3.weight(.medium))
            Text(detail).foregroundStyle(.secondary).multilineTextAlignment(.center).textSelection(.enabled)
        }.padding(30).frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

private extension View {
    func card() -> some View {
        padding(15).frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.primary.opacity(0.035), in: RoundedRectangle(cornerRadius: 12))
    }
}
