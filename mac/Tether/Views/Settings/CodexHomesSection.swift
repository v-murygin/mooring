import AppKit
import SwiftUI
import WMKit

/// Codex's accounts: one `CODEX_HOME` folder each, in the order of `codex_homes`, with Sign In,
/// Move Up and Remove per folder and Add Folder... below. Each change goes to
/// `tether config set codex_homes`.
struct CodexHomesSection: View {
    @Environment(StatusStore.self) private var status
    @Environment(ConfigStore.self) private var config
    @Environment(MenuCommands.self) private var commands
    @State private var choosing = false
    @State private var removing: Int?
    /// Why the last change or sign-in failed.
    @State private var problem: String?

    private static let agent = "codex"

    var body: some View {
        Section {
            if homes.isEmpty {
                Text(config.config == nil ? "Reading the folders…" : "No Codex folders.")
                    .foregroundStyle(.secondary)
            }
            ForEach(Array(homes.enumerated()), id: \.offset) { index, home in
                row(index: index, home: home)
            }
            HStack(spacing: 8) {
                notes
                Spacer(minLength: 12)
                if config.saving == "codex_homes" {
                    ProgressView()
                        .controlSize(.small)
                }
                Button("Add Folder…") { choosing = true }
                    .disabled(!editable)
            }
        } header: {
            Text(AccountsDisplay.title(agent: Self.agent))
        } footer: {
            Text("A Codex session without an account uses the first folder. Sign In opens Terminal.")
                .font(.callout)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.folder]) { result in
            guard case .success(let folder) = result else { return }
            if let next = CodexHomesEdit.add(folder, to: homes) {
                save(next)
            } else {
                problem = "\(folder.path) is already listed or is not a folder."
            }
        }
        .fileDialogConfirmationLabel("Add")
        .fileDialogMessage("Choose a CODEX_HOME folder for another Codex account.")
        .alert(
            removal?.title ?? "",
            isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }),
            presenting: removing
        ) { index in
            Button(removal?.button ?? "Remove", role: .destructive) {
                save(CodexHomesEdit.remove(at: index, from: homes))
            }
            Button("Cancel", role: .cancel) {}
        } message: { _ in
            Text(removal?.message ?? "")
        }
        .task { await config.load() }
    }

    // MARK: Rows

    private func row(index: Int, home: String) -> some View {
        let account = accounts.first { $0.id == index + 1 }
        let signedIn = account?.signedIn ?? false
        return AccountRowView(
            title: signedIn ? (account?.name ?? home) : "Not signed in",
            active: account?.active ?? false, subtitle: home, lines: account?.windows ?? [],
            fiveHour: account?.fiveHourPct, sevenDay: account?.sevenDayPct
        ) {
            HStack(spacing: 6) {
                Button("Sign In…") {
                    problem = commands.openSignInInTerminal(agent: Self.agent, id: index + 1)
                }
                .help("Signs this folder in to Codex in a Terminal window")
                Button {
                    save(CodexHomesEdit.moveToTop(at: index, in: homes))
                } label: {
                    Label("Move Up", systemImage: "arrow.up.to.line")
                        .labelStyle(.iconOnly)
                }
                .help("Move Up: make this the folder a session without an account uses")
                .disabled(!editable || index == 0)
                Button {
                    removing = index
                } label: {
                    Label("Remove", systemImage: "minus.circle")
                        .labelStyle(.iconOnly)
                }
                .help("Remove this folder from Tether")
                .disabled(!editable || homes.count < 2)
            }
        }
    }

    @ViewBuilder
    private var notes: some View {
        if let line = config.config == nil ? config.problem : problem {
            Label(line, systemImage: "xmark.octagon.fill")
                .symbolRenderingMode(.multicolor)
                .font(.callout)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    // MARK: State

    private var homes: [String] { config.config?.config.codexHomes ?? [] }

    private var accounts: [AccountRow] {
        status.accountGroups.first { $0.agent == Self.agent }?.rows ?? []
    }

    private var editable: Bool { config.config != nil && config.saving == nil }

    private var removal: CodexHomeRemoval? {
        removing.flatMap { homes.indices.contains($0) ? homes[$0] : nil }.map {
            CodexHomesEdit.removeConfirm(home: $0, liveSessions: status.agent?.sessionsLive ?? 0)
        }
    }

    private func save(_ next: [String]) {
        guard editable, next != homes else { return }
        problem = nil
        Task {
            let saved = await config.setCodexHomes(next)
            problem = saved == nil ? config.problem : nil
        }
    }
}
