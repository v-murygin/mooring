import AppKit
import SwiftUI
import UniformTypeIdentifiers
import WMKit

/// The folders the panel can use: a list with add and remove buttons beneath it. Each change
/// goes to `wm config set roots`; wm's warnings show under the list.
struct RootsEditor: View {
    /// What holds the agent; nil while nothing does.
    let lockReason: String?
    /// "Restart…" while the restart asks first.
    let restartTitle: String
    let onRestart: () -> Void

    @Environment(ConfigStore.self) private var config
    @Environment(StatusStore.self) private var status
    @State private var selection: Set<String> = []
    @State private var choosing = false
    /// Why the last change of the folders failed, as wm said it.
    @State private var saveProblem: String?

    private static let rowHeight: CGFloat = 24
    private static let visibleRows = 5

    var body: some View {
        Section {
            VStack(spacing: 0) {
                list
                Divider()
                buttons
            }
            .clipShape(.rect(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
            .padding(.vertical, 4)
            notes
            if AgentActions.rootsNeedRestart(wm: status.wm, agent: status.agent, lastSet: rootsSet) {
                LabeledContent {
                    Button(restartTitle, action: onRestart)
                        .disabled(lockReason != nil)
                        .lockedHelp(lockReason)
                } label: {
                    Label(AgentActions.rootsRestartNote, systemImage: "arrow.clockwise.circle.fill")
                        .foregroundStyle(.primary)
                }
            }
        } header: {
            Text("Folders the panel can use")
        } footer: {
            Text("The panel's folder browser and New session can only use these folders.")
                .font(.callout)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.folder], allowsMultipleSelection: true) { result in
            if case .success(let folders) = result {
                save(RootsEdit.adding(folders, to: roots))
            }
        }
        .fileDialogConfirmationLabel("Add")
        .fileDialogMessage("Choose the folders the panel can use.")
        .task { await config.load() }
    }

    private var roots: [String] { config.config?.config.roots ?? [] }

    private var rootsSet: ConfigSetAnswer? {
        config.lastSet?.key == "roots" ? config.lastSet : nil
    }

    private var editable: Bool { config.config != nil && config.saving == nil }

    private var list: some View {
        List(selection: $selection) {
            if roots.isEmpty {
                Text(config.config == nil ? "Reading the folders…" : "Your home folder (no folders set)")
                    .foregroundStyle(.secondary)
                    .selectionDisabled()
            }
            ForEach(roots, id: \.self) { root in
                row(root)
                    .tag(root)
                    .contextMenu {
                        Button("Show in Finder") {
                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: expanded(root))])
                        }
                        Button("Remove") { save(RootsEdit.removing(root, from: roots)) }
                            .disabled(!editable)
                    }
            }
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .background(Color(nsColor: .textBackgroundColor))
        .frame(height: Self.rowHeight * CGFloat(min(max(roots.count, 1), Self.visibleRows)) + 8)
        .onDeleteCommand { removeSelected() }
        .accessibilityLabel("Folders the panel can use")
    }

    private func row(_ root: String) -> some View {
        Label {
            Text(root)
                .lineLimit(1)
                .truncationMode(.middle)
        } icon: {
            Image(nsImage: icon(root))
                .resizable()
                .frame(width: 16, height: 16)
        }
        .help(root)
    }

    /// Square add and remove buttons beneath the list.
    private var buttons: some View {
        HStack(spacing: 0) {
            Button {
                choosing = true
            } label: {
                squareLabel("Add folders", systemImage: "plus")
            }
            .help("Add folders")
            .disabled(!editable)
            Divider()
                .frame(height: 14)
            Button {
                removeSelected()
            } label: {
                squareLabel("Remove the selected folders", systemImage: "minus")
            }
            .help("Remove the selected folders")
            .disabled(!editable || selection.isDisjoint(with: roots))
            Spacer()
            if config.saving == "roots" {
                ProgressView()
                    .controlSize(.small)
                    .padding(.trailing, 8)
            }
        }
        .buttonStyle(.borderless)
        .background(Color(nsColor: .controlBackgroundColor))
    }

    /// A symbol-only label whose title is what VoiceOver reads.
    private func squareLabel(_ title: String, systemImage: String) -> some View {
        Label(title, systemImage: systemImage)
            .labelStyle(.iconOnly)
            .frame(width: 26, height: 22)
            .contentShape(.rect)
    }

    @ViewBuilder
    private var notes: some View {
        // A failed read shows here; a failed save of another setting belongs to its own tab.
        if let problem = config.config == nil ? config.problem : saveProblem {
            Label(problem, systemImage: "xmark.octagon.fill")
                .symbolRenderingMode(.multicolor)
                .font(.callout)
                .textSelection(.enabled)
        }
        ForEach(rootsSet?.warnings ?? [], id: \.self) { warning in
            Label(warning, systemImage: "exclamationmark.triangle.fill")
                .symbolRenderingMode(.multicolor)
                .font(.callout)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func removeSelected() {
        guard editable else { return }
        let next = roots.reduce(roots) { list, root in
            selection.contains(root) ? RootsEdit.removing(root, from: list) : list
        }
        save(next)
    }

    private func save(_ next: [String]) {
        guard editable, next != roots else { return }
        selection = []
        Task {
            let saved = await config.set("roots", to: next)
            saveProblem = saved == nil ? config.problem : nil
        }
    }

    /// The folder's own icon; the plain folder icon for one that is not there.
    private func icon(_ root: String) -> NSImage {
        let path = expanded(root)
        return FileManager.default.fileExists(atPath: path)
            ? NSWorkspace.shared.icon(forFile: path)
            : NSWorkspace.shared.icon(for: .folder)
    }

    private func expanded(_ root: String) -> String {
        (root as NSString).expandingTildeInPath
    }
}
