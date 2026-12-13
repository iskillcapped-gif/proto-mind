import SwiftUI

struct ConversationWelcomeView: View {
    @ObservedObject var model: AppModel
    var conversationID: UUID? = nil
    var panel: WorkspacePanelModel? = nil
    @Environment(\.workspacePresentations) private var presentations
    private var context: ConversationComposerContext { ConversationComposerContext(app: model, id: conversationID ?? model.selectedID) }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 14) {
                CubeEmblem().frame(width: 42, height: 48)
                Text(L10n.text("Чем займёмся?")).font(.system(size: 29, weight: .semibold))
                    .minimumScaleFactor(0.76).accessibilityAddTraits(.isHeader)
            }.padding(.bottom, 7)
            Button { model.showMe.open(context.id) } label: {
                HStack(spacing: 14) {
                    PanelIcon(name: "play.rectangle.on.rectangle", size: 38)
                    VStack(alignment: .leading, spacing: 5) {
                        Text("Show Me").font(.system(size: 16, weight: .semibold))
                        Text(L10n.pick("Запишите экран или разберите видео и звук.", "Record your screen or explore a video or audio clip."))
                            .font(.system(size: 13)).foregroundStyle(.secondary).lineSpacing(2)
                    }
                    Spacer(minLength: 0)
                    Image(systemName: "arrow.up.right").foregroundStyle(PanelDesign.tint)
                }.padding(17).contentShape(Rectangle())
                .background(LinearGradient(colors: [PanelDesign.tint.opacity(0.12), PanelDesign.tint.opacity(0.04)],
                                           startPoint: .topLeading, endPoint: .bottomTrailing), in: RoundedRectangle(cornerRadius: 15))
                .overlay(RoundedRectangle(cornerRadius: 15).strokeBorder(PanelDesign.tint.opacity(0.22)))
            }.buttonStyle(.nativeHover(minSize: 28, cornerRadius: 15)).disabled(context.busy)
            ViewThatFits(in: .horizontal) {
                cards(columns: 2).frame(minWidth: 398)
                cards(columns: 1)
            }
        }.multilineTextAlignment(.leading).frame(maxWidth: 610, alignment: .leading)
            .padding(.horizontal, 22).frame(maxWidth: .infinity)
    }

    private func cards(columns: Int) -> some View {
        LazyVGrid(columns: Array(repeating: GridItem(.flexible(minimum: 100), spacing: 12), count: columns), alignment: .leading, spacing: 12) {
            card(L10n.text("Вернуться к работе"), detail: L10n.pick("История чатов", "Chat history"), icon: "clock.arrow.circlepath") {
                model.openConversationHistory()
            }
            card(L10n.text("Открыть проект"), detail: L10n.text("Выбрать папку для работы"), icon: "folder") {
                if let id = conversationID { model.choosePanelWorkspace(conversationID: id, in: panel) } else { model.chooseWorkspace() }
            }
            card(L10n.text("Обсудить идею"), detail: L10n.pick("Начать с наброска", "Start with a rough idea"), icon: "lightbulb") {
                let prompt = L10n.text("Помоги мне разобраться с идеей: ")
                context.setDraft(context.draft.isEmpty ? prompt : context.draft + "\n" + prompt)
            }
            card(L10n.text("Вспомнить важное"), detail: L10n.pick("Открыть память", "Browse memory"), icon: "brain.head.profile") {
                Task {
                    if context.conversation?.workspacePath != nil { await model.openProjectMemory(conversationID: context.id, in: presentations) }
                    else if conversationID == nil { await model.showLibrary(.memory) }
                    else if let id = context.id { model.choosePanelWorkspace(conversationID: id, in: panel) }
                }
            }
        }
    }

    private func card(_ title: String, detail: String, icon: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 12) {
                Image(systemName: icon).font(.system(size: 17)).foregroundStyle(.secondary)
                    .frame(width: 23, height: 23).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(.system(size: 14, weight: .medium))
                    Text(detail).font(.system(size: 12)).foregroundStyle(.secondary)
                }
            }.frame(maxWidth: .infinity, minHeight: 43, alignment: .leading)
                .panelCard().contentShape(Rectangle())
        }.buttonStyle(.nativeHover(minSize: 28, cornerRadius: 13)).disabled(context.busy)
    }
}
