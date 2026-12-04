import AppKit
import SwiftUI
import WMKit

struct PowerTab: View {
    @Environment(StatusStore.self) private var status
    @Environment(ConfigStore.self) private var config
    @Environment(RemoteAccess.self) private var remote

    var body: some View {
        Form {
            keepAwake
            if let power = status.wm?.power {
                sleepSettings(power)
                if PowerText.showsLidBox(power) {
                    remoteBox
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

    // MARK: Remote access

    private var remoteState: RemoteAccessState? {
        status.agent?.keepAwake?.remote
    }

    private var remoteMode: KeepAwakeWhen? {
        current?.lid?.value
    }

    private var remoteBox: some View {
        Section {
            Text(RemoteAccessText.explanation)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if current?.lid == nil {
                Text("Update the agent to use remote access.")
                    .foregroundStyle(.secondary)
            } else {
                choice(
                    "Remote access", key: "keep_awake.lid", value: current?.lid,
                    options: [
                        (.off, "Off"),
                        (.sessions, "While sessions run"),
                        (.always, "Always"),
                    ],
                    note: remoteMode == .always
                        ? "Close the lid and walk away: sessions start from the panel or Telegram."
                        : nil
                )
                if remoteMode != .off {
                    choice(
                        "Battery floor", key: "keep_awake.battery_floor", value: current?.batteryFloor,
                        options: RemoteBatteryFloor.allCases.map { ($0, "\($0.rawValue)%") },
                        note: "On battery, under this level the Mac may sleep again."
                    )
                    LabeledContent("Now") {
                        Label(RemoteAccessText.line(remoteState), systemImage: remoteSymbol)
                            .multilineTextAlignment(.trailing)
                    }
                    .accessibilityElement(children: .combine)
                }
            }
            permissionRow
            Link(RemoteAccessText.closedDisplayLink, destination: RemoteAccessText.closedDisplayURL)
        } header: {
            Text("Remote access with the lid closed")
        }
        .onAppear { remote.refresh() }
    }

    private var remoteSymbol: String {
        switch remoteState?.state.value {
        case .on?: "checkmark.circle.fill"
        case .needsPermission?, .pausedHot?, .pausedBattery?: "exclamationmark.triangle.fill"
        default: "moon.zzz"
        }
    }

    private var permissionRow: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                Text(remote.granted ? RemoteAccessText.granted : RemoteAccessText.missing)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                if remote.granted {
                    Button(RemoteAccessText.removeButton) { Task { await remote.remove() } }
                        .disabled(remote.working)
                } else {
                    Button(RemoteAccessText.allowButton) { Task { await askToAllow() } }
                        .disabled(remote.working)
                }
            }
            if let message = remote.message {
                Label(message, systemImage: "exclamationmark.triangle.fill")
                    .foregroundStyle(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .contain)
    }

    private func askToAllow() async {
        remote.askToAllow()
        guard remote.confirming else { return }
        if LidConfirmAlert.make(RemoteAccessText.confirm).run() {
            await remote.confirmAllow()
        } else {
            remote.cancelConfirm()
        }
    }
}
