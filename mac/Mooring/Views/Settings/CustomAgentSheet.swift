import SwiftUI
import UniformTypeIdentifiers
import WMKit

/// Add Agent… and Edit…: an ACP agent's name (fixed once saved), label, command, arguments and
/// environment. Check runs `wm agents check` on what is typed; a failed check does not block
/// Save, since an agent that wants a sign-in first fails it.
struct CustomAgentSheet: View {
    let editing: CustomAgent?
    let taken: [String]
    let onSave: (CustomAgent) -> Void

    @Environment(ConfigStore.self) private var config
    @Environment(\.dismiss) private var dismiss
    @State private var draft = CustomAgentEdit.Draft()
    @State private var choosing = false
    @State private var checking = false
    @State private var check: Result<AgentsCheckAnswer, ConfigStore.CheckFailure>?

    var body: some View {
        VStack(spacing: 0) {
            Form {
                Section {
                    TextField("Name", text: $draft.name, prompt: Text("goose"))
                        .disabled(editing != nil)
                        .help(editing != nil ? "Sessions and schedules keep the name, so it stays" : "")
                    TextField("Label", text: $draft.label, prompt: Text("Shown instead of the name"))
                    LabeledContent("Command") {
                        HStack {
                            TextField("Command", text: $draft.command, prompt: Text("/opt/homebrew/bin/goose"))
                                .labelsHidden()
                                .font(.body.monospaced())
                            Button("Choose…") { choosing = true }
                        }
                    }
                    TextField("Arguments", text: $draft.arguments, prompt: Text("acp"))
                        .font(.body.monospaced())
                    if let args = CustomAgentEdit.split(draft.arguments), args.count > 1 {
                        Text(args.map { "‹\($0)›" }.joined(separator: " "))
                            .font(.callout.monospaced())
                            .foregroundStyle(.secondary)
                    }
                } footer: {
                    Text("A program name is looked up on the agent's PATH. It runs shell commands without asking, in every mode.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                environmentSection
                checkSection
            }
            .formStyle(.grouped)
            Divider()
            HStack {
                ForEach(problems.prefix(1), id: \.self) { line in
                    Text(line)
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Button(editing == nil ? "Add" : "Save") {
                    if let agent = CustomAgentEdit.agent(draft, taken: taken) {
                        onSave(agent)
                        dismiss()
                    }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(!problems.isEmpty)
            }
            .padding(16)
        }
        .frame(width: 520, height: 560)
        .onAppear { if let editing { draft = CustomAgentEdit.Draft(editing) } }
        .onChange(of: draft) { check = nil }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.unixExecutable, .item]) { result in
            if case .success(let file) = result { draft.command = file.path }
        }
        .fileDialogConfirmationLabel("Choose")
        .fileDialogMessage("Choose the agent's program.")
    }

    private var environmentSection: some View {
        Section {
            ForEach($draft.env) { $row in
                HStack {
                    TextField("Name", text: $row.name, prompt: Text("NAME"))
                        .labelsHidden()
                        .font(.body.monospaced())
                    TextField("Value", text: $row.value, prompt: Text("value"))
                        .labelsHidden()
                        .font(.body.monospaced())
                    Button {
                        draft.env.removeAll { $0.id == row.id }
                    } label: {
                        Label("Remove", systemImage: "minus.circle")
                            .labelStyle(.iconOnly)
                    }
                    .buttonStyle(.borderless)
                    .help("Remove this variable")
                }
            }
            HStack {
                Spacer()
                Button("Add Variable") { draft.env.append(CustomAgentEdit.EnvRow()) }
            }
        } header: {
            Text("Environment")
        } footer: {
            Text("Kept in the agent's config on this Mac; never sent to the panel.")
                .font(.callout)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private var checkSection: some View {
        Section {
            HStack(alignment: .firstTextBaseline) {
                checkLine
                Spacer(minLength: 12)
                if checking {
                    ProgressView()
                        .controlSize(.small)
                }
                Button("Check") { Task { await runCheck() } }
                    .disabled(checking || CustomAgentEdit.split(draft.arguments) == nil
                        || draft.command.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
    }

    @ViewBuilder
    private var checkLine: some View {
        switch check {
        case nil:
            Text("Check starts the agent once to see that it speaks ACP.")
                .foregroundStyle(.secondary)
        case .success(let answer) where answer.works:
            Label(
                "Speaks ACP" + (answer.version.map { ", version \($0)" } ?? "")
                    + (answer.error.map { ". \($0)" } ?? ""),
                systemImage: answer.error == nil ? "checkmark.circle.fill" : "exclamationmark.triangle.fill"
            )
            .symbolRenderingMode(.multicolor)
        case .success(let answer):
            Label(answer.error ?? "It did not answer as an ACP agent", systemImage: "xmark.octagon.fill")
                .symbolRenderingMode(.multicolor)
        case .failure(let failure):
            Label(failure.message, systemImage: "xmark.octagon.fill")
                .symbolRenderingMode(.multicolor)
        }
    }

    private var problems: [String] { CustomAgentEdit.problems(draft, taken: taken) }

    private func runCheck() async {
        guard let args = CustomAgentEdit.split(draft.arguments) else { return }
        checking = true
        let env = Dictionary(
            draft.env.filter { !$0.name.isEmpty }.map { ($0.name, $0.value) }, uniquingKeysWith: { _, last in last }
        )
        let command = [draft.command.trimmingCharacters(in: .whitespaces)] + args
        let answer = await config.checkAgent(command: command, env: env)
        checking = false
        check = answer
    }
}
