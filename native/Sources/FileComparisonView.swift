import SwiftUI

struct FileComparisonView: View {
    let comparison: FileComparison
    @WorkspaceDismiss private var dismiss
    @State private var stacked = false

    var body: some View {
        GeometryReader { geometry in
            let wide = geometry.size.width >= 530
            let split = wide && !stacked
            VStack(alignment: .leading, spacing: 12) {
                HStack(spacing: 10) {
                    Image(systemName: "rectangle.split.2x1").font(.title2).foregroundStyle(.secondary)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(verbatim: comparison.title).font(.headline).lineLimit(1)
                            .truncationMode(.middle).help(comparison.path)
                        if !comparison.sections.isEmpty {
                            Text(comparison.aggregate ? L10n.pick("Изменения за задачу", "Changes across this task")
                                 : L10n.pick("Правки из журнала задачи", "Edits from the task log"))
                                .foregroundStyle(.secondary).font(.caption)
                        }
                    }
                    Spacer(minLength: 0)
                    if wide && !comparison.sections.isEmpty {
                        Picker(L10n.pick("Вид", "View"), selection: $stacked) {
                            Text(L10n.pick("Рядом", "Side by side")).tag(false)
                            Text(L10n.pick("Списком", "Inline")).tag(true)
                        }.labelsHidden().pickerStyle(.segmented).fixedSize()
                    }
                    PanelDismissButton { dismiss() }.keyboardShortcut(.cancelAction)
                }
                if comparison.sections.isEmpty {
                    VStack(spacing: 12) {
                        Image(systemName: "doc.text.magnifyingglass").font(.system(size: 28)).foregroundStyle(.secondary)
                        Text(L10n.pick("Нет сохранённого сравнения", "No saved comparison")).font(.headline)
                        Text(L10n.pick("В журнале задачи нет пригодного для сравнения текста этой правки. С тех пор файл мог измениться.",
                                       "The task log has no usable text for this edit. The file may have changed since then."))
                            .font(.callout).foregroundStyle(.secondary).frame(maxWidth: 380)
                    }.multilineTextAlignment(.center).frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    if comparison.partial {
                        Label(L10n.pick("Показаны только сохранившиеся фрагменты. Часть изменений недоступна.",
                                        "Only saved excerpts are shown. Some changes are unavailable."), systemImage: "info.circle")
                            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                    VStack(spacing: 0) {
                        HStack(spacing: 0) {
                            column(L10n.pick("До", "Before"), mark: "−", color: .red)
                            if split { Divider().frame(height: 30) }
                            column(L10n.pick("После", "After"), mark: "+", color: .green)
                        }.background(PanelDesign.fill)
                        Divider()
                        ScrollView {
                            LazyVStack(alignment: .leading, spacing: 0) {
                                ForEach(comparison.sections) { section in
                                    if !comparison.aggregate && comparison.editCount > 1 {
                                        Text(L10n.pick("Правка \(section.id) из \(comparison.editCount)",
                                                       "Edit \(section.id) of \(comparison.editCount)"))
                                            .font(.caption.weight(.medium)).foregroundStyle(.secondary)
                                            .padding(.horizontal, 12).padding(.vertical, 8)
                                            .frame(maxWidth: .infinity, alignment: .leading).background(PanelDesign.fill)
                                    }
                                    ForEach(section.rows.indices, id: \.self) { index in
                                        row(section.rows[index], split: split)
                                    }
                                }
                            }.textSelection(.enabled)
                        }
                    }.clipShape(RoundedRectangle(cornerRadius: 10))
                        .overlay(RoundedRectangle(cornerRadius: 10).stroke(NativeTheme.hairline))
                }
            }.padding(geometry.size.width < 400 ? 12 : 22)
        }.workspacePageSize(width: 900, height: 620).workspaceBackground(NativeTheme.canvas)
    }

    private func column(_ title: String, mark: String, color: Color) -> some View {
        HStack(spacing: 7) {
            Text(mark).foregroundStyle(color).font(.system(.body, design: .monospaced).weight(.semibold))
            Text(title).font(.callout.weight(.medium))
        }.padding(.leading, 12).frame(maxWidth: .infinity, minHeight: 34, alignment: .leading)
    }

    @ViewBuilder private func row(_ row: FileComparison.Row, split: Bool) -> some View {
        if row.gap {
            Image(systemName: "ellipsis").foregroundStyle(.tertiary).frame(maxWidth: .infinity, minHeight: 21)
                .background(PanelDesign.fill)
        } else if split {
            HStack(alignment: .top, spacing: 0) {
                cell(row.before, context: row.context, before: true)
                Divider()
                cell(row.after, context: row.context, before: false)
            }
        } else if row.context {
            cell(row.after, context: true, before: false)
        } else {
            if let before = row.before { cell(before, context: false, before: true) }
            if let after = row.after { cell(after, context: false, before: false) }
        }
    }

    private func cell(_ line: FileComparison.Line?, context: Bool, before: Bool) -> some View {
        let color: Color = before ? .red : .green
        return HStack(alignment: .firstTextBaseline, spacing: 6) {
            Text(line?.number.map(String.init) ?? "").foregroundStyle(.secondary)
                .font(.system(size: 10, design: .monospaced)).frame(minWidth: 26, alignment: .trailing)
            Text(context || line == nil ? " " : before ? "−" : "+").foregroundStyle(color)
            Text(verbatim: line?.text ?? "").fixedSize(horizontal: false, vertical: true)
                .foregroundStyle(context ? Color.secondary : Color.primary)
        }.font(.system(size: 12, design: .monospaced)).padding(.horizontal, 7).padding(.vertical, 4)
            .frame(maxWidth: .infinity, minHeight: 23, alignment: .topLeading)
            .background(context || line == nil ? Color.clear : color.opacity(0.11))
    }
}
