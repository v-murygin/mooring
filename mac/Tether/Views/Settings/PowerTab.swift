import AppKit
import SwiftUI
import WMKit

struct PowerTab: View {
    @Environment(StatusStore.self) private var status
    @Environment(ConfigStore.self) private var config
    @Environment(LidSleep.self) private var lid

    var body: some View {
        Form {
            keepAwake
            if let power = status.wm?.power {
                sleepSettings(power)
                if PowerText.showsLidBox(power) {
                    lidBox(power)
                }
            } else {
                Section("This Mac's sleep settings") {
                    Text("Not available until the agent answers.")
                        .foregroundStyle(.secondary)
                }
            }
        }
        .formStyle(.grouped)
        .settingsPane()
        .task { await config.load() }
    }

    // MARK: Keep awake

    private var current: KeepAwakeSettings? {
        config.config?.config.keepAwake
    }

    private var showsPowerChoice: Bool {
        PowerText.showsPowerChoice(status.wm?.power)
    }

    private var keepAwake: some View {
        Section("Keep the Mac awake") {
            if let refusal = VersionCheck.refusal(.configGet, availability: status.availability) {
                // The agent's version, not a failure: said as the other tabs say it.
                Label(refusal, systemImage: "exclamationmark.circle")
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            } else if let problem = config.problem {
                Label(problem, systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
            choice(
                "When", key: "keep_awake.when", value: current?.when,
                options: [
                    (.off, "Off"),
                    (.sessions, "While sessions run"),
                    (.always, "Always while the agent runs"),
                ],
                note: whenNote
            )
            if showsPowerChoice {
                choice(
                    "Power", key: "keep_awake.power", value: current?.power,
                    options: [(.ac, "Only on power adapter"), (.any, "On battery too")],
                    note: PowerText.powerChoiceNote(status.wm?.power)
                )
            }
            choice(
                "Display", key: "keep_awake.display", value: current?.display,
                options: [(.allow, "Let the display sleep"), (.on, "Keep the display on")],
                note: "The display going dark does not stop anything: the agent and sessions keep running."
            )
            now
        }
    }

    private var whenNote: String? {
        switch current?.when.value {
        case .sessions?:
            "A session counts while its tmux pane is open - also while it waits for your reply, "
                + "because a sleeping Mac cannot take it."
        case .always?:
            "Needed for scheduled runs and remote starts: a schedule never starts on a sleeping Mac."
        default:
            nil
        }
    }

    /// A menu of the setting's values; picking one writes it, and the agent applies it within seconds.
    private func choice<Value: RawRepresentable & Hashable & Sendable>(
        _ title: String, key: String, value: ContractEnum<Value>?,
        options: [(Value, String)], note: String?
    ) -> some View where Value.RawValue == String {
        let selection = Binding<Value?>(
            get: { value?.value },
            set: { picked in
                guard let picked else { return }
                Task { await config.set(key, to: picked.rawValue) }
            }
        )
        return Picker(selection: selection) {
            if let value, value.value == nil {
                Text("\(value.text) (from a newer agent)").tag(Value?.none)
            }
            ForEach(options, id: \.0) { option in
                Text(option.1).tag(Value?.some(option.0))
            }
        } label: {
            Text(title)
            if let note {
                Text(note)
            }
        }
        .disabled(value == nil || config.saving != nil)
    }

    private var now: some View {
        LabeledContent("Now") {
            VStack(alignment: .trailing, spacing: 2) {
                Text(nowText)
                if let pid = status.agent?.keepAwake?.pid, status.agent?.keepAwake?.active == true {
                    Text("caffeinate pid " + String(pid))
                        .font(.callout.monospacedDigit())
                        .foregroundStyle(.secondary)
                }
            }
            .multilineTextAlignment(.trailing)
            .textSelection(.enabled)
        }
        .accessibilityElement(children: .combine)
    }

    private var nowText: String {
        guard let state = status.agent?.keepAwake else { return "Not reported yet" }
        return state.reason ?? (state.active ? "Keeping this Mac awake" : "Not keeping this Mac awake")
    }

    // MARK: This Mac's own settings

    private func sleepSettings(_ power: PowerFacts) -> some View {
        Section {
            LabeledContent("Idle sleep", value: PowerText.idleSleep(power))
            LabeledContent("Display sleep", value: PowerText.displaySleep(power))
            if let holders = PowerText.holders(power) {
                Text(holders)
            }
        } header: {
            Text("This Mac's sleep settings")
        } footer: {
            Text("Change these in System Settings > \(PowerText.settingsPane(power)).")
        }
    }

    // MARK: Lid

    private func lidBox(_ power: PowerFacts) -> some View {
        Section("Lid closed") {
            Text(PowerText.lidExplanation)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Link(LidText.closedDisplayLink, destination: LidText.closedDisplayURL)
            lidState
            Text(LidText.measured)
                .font(.callout)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var lidState: some View {
        let state = lid.state
        return VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                if state == .awake {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .foregroundStyle(.orange)
                        .accessibilityHidden(true)
                }
                Text(LidText.row(state))
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                if state != .sleeps {
                    Button(LidText.undoButton) { Task { await lid.undo() } }
                        .disabled(!state.canUndo || lid.working)
                        .help(state == .unknown ? LidText.unknownHelp : "")
                }
                if state != .awake {
                    Button(LidText.enableButton) { Task { await askToEnable() } }
                        .disabled(!state.canEnable || lid.working)
                        .help(state == .unknown ? LidText.unknownHelp : "")
                }
            }
            if state == .unknown {
                Text(LidText.unknownHelp)
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            if let message = lid.message {
                Label(message, systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .contain)
    }

    private func askToEnable() async {
        lid.askToEnable()
        guard lid.confirming else { return }
        if LidConfirmAlert.make(LidText.confirm).run() {
            await lid.confirmEnable()
        } else {
            lid.cancelConfirm()
        }
    }
}
