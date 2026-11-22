import ServiceManagement
import SwiftUI
import WMKit

struct AgentTab: View {
    @Environment(StatusStore.self) private var status
    @Environment(ActionRunner.self) private var runner
    @Environment(SettingsRouter.self) private var router
    @Environment(DoctorStore.self) private var doctor

    @State private var asking: AgentConfirm?
    @State private var ctlResult: CtlResult?
    @State private var pendingRun: ConfirmedRun?
    @State private var preparingUpdate = false
    @State private var updateProblem: String?

    /// The end of the last Start, Stop or Restart from this tab.
    private struct CtlResult: Equatable {
        let ok: Bool
        let text: String
        let followUp: AgentFollowUp?
    }

    var body: some View {
        Form {
            switch status.availability {
            case .unknown:
                Section {
                    LabeledContent("Run the agent") { ProgressView().controlSize(.small) }
                }
            case .missing:
                missingSection
            case .preContract:
                versionSection
            case .newerContract:
                runSection
                newerAgentSection
            case .ready:
                runSection
                if let fuse = status.wm?.fuse, fuse.tripped {
                    fuseSection(fuse)
                }
                WatchdogSection(
                    job: status.wm?.jobs.watchdog,
                    file: status.watchdog,
                    now: status.now,
                    locked: locked,
                    onInstall: installWatchdog,
                    onStart: { Task { await ctl(.start) } }
                )
                versionSection
                repairSection
                RootsEditor(locked: locked, restartTitle: restartTitle, onRestart: restart)
            }
        }
        .formStyle(.grouped)
        .settingsPane()
        .confirmsRun($pendingRun)
        .alert(
            asking?.title ?? "",
            isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }),
            presenting: asking
        ) { confirm in
            Button(confirm.button) { Task { await ctl(confirm.action) } }
                .keyboardShortcut(.defaultAction)
            Button("Cancel", role: .cancel) {}
        } message: { confirm in
            Text(confirm.message)
        }
        .onChange(of: router.pendingAction, initial: true) { _, action in
            take(action)
        }
        .onChange(of: runner.endedAt) { _, ended in
            // The output sheet is modal on this window, so the tab that started a run sees it end.
            guard ended != nil, let command = runner.shown?.command, AgentActions.rerunsDoctor(after: command) else { return }
            Task { await doctor.run() }
        }
        .task(id: ctlResult) {
            // A success line goes after a while; a failure stays until the next action.
            guard ctlResult?.ok == true else { return }
            try? await Task.sleep(for: .seconds(5))
            if !Task.isCancelled { ctlResult = nil }
        }
    }

    private var locked: Bool { runner.actionsLocked }

    // MARK: Run

    private var runSection: some View {
        Section {
            runRow
            if case .toggle = runControls {
                LabeledContent("Status") {
                    Text(jobText)
                        .textSelection(.enabled)
                }
            }
            LabeledContent {
                Button(restartTitle, action: restart)
                    .disabled(locked || runState == .off)
                    .lockedHelp(locked)
            } label: {
                Text("Restart the agent")
                Text("Sessions keep running; the panel reconnects in a few seconds.")
            }
            ctlLine
        }
    }

    @ViewBuilder
    private var runRow: some View {
        let footnote = "Stopped stays stopped across restarts until you start it here, in the panel or in Telegram."
        if runControls == .startStop {
            LabeledContent {
                HStack {
                    Button("Start") { Task { await ctl(.start) } }
                    Button("Stop…") { perform(AgentActions.setRunning(false)) }
                }
                .disabled(locked)
                .lockedHelp(locked)
            } label: {
                Text("Run the agent")
                Text(footnote)
            }
        } else if runState == .unknown {
            LabeledContent {
                HStack {
                    Text("Unknown")
                        .foregroundStyle(.secondary)
                    Button("Try Again") { Task { await status.refreshAfterAction() } }
                        .disabled(status.refreshing)
                }
            } label: {
                Text("Run the agent")
                Text(footnote)
            }
        } else {
            Toggle(isOn: Binding(get: { runState == .on }, set: { perform(AgentActions.setRunning($0)) })) {
                Text("Run the agent")
                Text(footnote)
            }
            .controlSize(.mini)
            .disabled(locked)
            .lockedHelp(locked)
        }
    }

    private var runState: AgentRunState { AgentActions.runState(status.wm?.jobs.agent) }

    private var runControls: AgentRunControls {
        AgentActions.runControls(availability: status.availability, job: status.wm?.jobs.agent)
    }

    private var restartTitle: String { restartAsks ? "Restart…" : "Restart" }

    private var restartAsks: Bool {
        if case .confirm = AgentActions.restart(agent: status.agent) { true } else { false }
    }

    private var jobText: String {
        guard let job = status.wm?.jobs.agent else { return "Not read yet" }
        switch runState {
        case .unknown:
            return "Unknown - launchctl did not answer in time"
        case .off:
            if !job.plist { return "Not installed" }
            return job.enabled == false ? "Stopped by you" : "Not loaded"
        case .on:
            switch job.running {
            case true?: return job.pid.map { "Running, pid \($0)" } ?? "Running"
            case false?: return "Loaded, not running"
            case nil: return "Loaded; whether it runs is unknown"
            }
        }
    }

    /// The `wm ctl` on its way, or how the last one ended, with the one button that helps.
    @ViewBuilder
    private var ctlLine: some View {
        if let action = status.ctlRunning {
            HStack(spacing: 8) {
                ProgressView()
                    .controlSize(.small)
                Text(running(action))
                    .foregroundStyle(.secondary)
            }
        } else if let result = ctlResult {
            HStack(alignment: .firstTextBaseline) {
                Label {
                    Text(result.text)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                } icon: {
                    Image(systemName: result.ok ? "checkmark.circle.fill" : "xmark.circle.fill")
                        .foregroundStyle(result.ok ? .green : .red)
                }
                Spacer()
                followUpButton(result.followUp)
            }
        }
    }

    @ViewBuilder
    private func followUpButton(_ followUp: AgentFollowUp?) -> some View {
        switch followUp {
        case .start?:
            Button("Start") { Task { await ctl(.start) } }
                .disabled(locked)
        case .tryAgain(let action)?:
            Button("Try Again") { Task { await ctl(action) } }
                .disabled(locked)
        case .openLoginItems?:
            Button("Open Login Items") { SMAppService.openSystemSettingsLoginItems() }
        case nil:
            EmptyView()
        }
    }

    private func running(_ action: CtlAction) -> String {
        switch action {
        case .start: "Starting…"
        case .stop: "Stopping…"
        case .restart: "Restarting…"
        case .update: "Updating…"
        }
    }

    private func perform(_ step: AgentStep) {
        switch step {
        case .run(let action): Task { await ctl(action) }
        case .confirm(let confirm): asking = confirm
        }
    }

    private func restart() {
        perform(AgentActions.restart(agent: status.agent))
    }

    private func ctl(_ action: CtlAction) async {
        guard !locked else {
            ctlResult = CtlResult(ok: false, text: ActionRunner.busyMessage, followUp: nil)
            return
        }
        ctlResult = nil
        let outcome = await status.ctl(action)
        switch outcome.reply(CtlAnswer.self) {
        case .ok:
            ctlResult = CtlResult(ok: true, text: AgentActions.done(action), followUp: nil)
        case .failed(let failure):
            ctlResult = CtlResult(
                ok: false, text: failure.message, followUp: AgentActions.followUp(failure, after: action)
            )
        case let reply:
            ctlResult = CtlResult(ok: false, text: reply.message ?? "", followUp: nil)
        }
    }

    // MARK: Fuse

    private func fuseSection(_ fuse: Fuse) -> some View {
        Section {
            LabeledContent {
                Button("Clear and Start") { Task { await ctl(.start) } }
                    .disabled(locked)
                    .lockedHelp(locked)
            } label: {
                Label("The agent stopped itself after repeated crashes", systemImage: "exclamationmark.triangle.fill")
                    .symbolRenderingMode(.multicolor)
                if let since = fuse.since {
                    Text("Stopped " + Ages.since(since, now: status.now()))
                }
            }
            if let note = fuse.note, !note.isEmpty {
                Text(note)
                    .font(.callout.monospaced())
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(8)
                    .background(Color(nsColor: .textBackgroundColor), in: .rect(cornerRadius: 6))
                    .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
            }
        }
    }

    // MARK: Version

    private var versionActions: AgentVersionActions {
        AgentActions.versionActions(
            app: AppIdentity.version, agent: status.agent, wm: status.wm, availability: status.availability
        )
    }

    private var verdict: VersionVerdict {
        VersionCheck.verdict(
            app: AppIdentity.version, agent: status.agent, wm: status.wm, availability: status.availability
        )
    }

    private func versionMessage(_ verdict: VersionVerdict) -> String? {
        verdict.message(
            app: AppIdentity.version,
            running: status.agent.flatMap { SemVer($0.agentVersion) },
            onDisk: status.wm.flatMap { SemVer($0.wmVersion) }
        )
    }

    private var versionSection: some View {
        let actions = versionActions
        let verdict = verdict
        return Section("Version") {
            LabeledContent("Running agent", value: runningVersion)
            LabeledContent("wm on disk", value: onDiskVersion)
            LabeledContent("This app", value: AppIdentity.version.description)
            if case .appOlder = verdict, let message = versionMessage(verdict) {
                Label(message, systemImage: "exclamationmark.circle")
                    .foregroundStyle(.secondary)
            }
            if let title = actions.restartToRunTitle {
                LabeledContent {
                    Button(restartAsks ? title + "…" : title, action: restart)
                        .disabled(locked)
                        .lockedHelp(locked)
                } label: {
                    Text("A newer agent is installed")
                    Text("The agent still runs the version it started with.")
                }
            }
            if let update = actions.update {
                LabeledContent {
                    HStack(spacing: 8) {
                        if preparingUpdate {
                            ProgressView()
                                .controlSize(.small)
                        }
                        Button(update.title) { startUpdate(update) }
                            .disabled(locked || preparingUpdate)
                            .lockedHelp(locked)
                    }
                } label: {
                    Text(updateLine(update))
                    if update.preContract {
                        Text("This agent has no JSON commands yet. The app shows the install line first.")
                    }
                }
                if let problem = updateProblem {
                    Label(problem, systemImage: "xmark.octagon.fill")
                        .symbolRenderingMode(.multicolor)
                        .font(.callout)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private var runningVersion: String {
        if let version = status.agent?.agentVersion { return version }
        switch status.availability {
        case .preContract: return "Unknown"
        default: return runState == .unknown ? "Unknown" : "Not running"
        }
    }

    private var onDiskVersion: String {
        if let version = status.wm?.wmVersion { return version }
        return status.availability == .preContract ? "Older than \(ContractVersion.minAgent)" : "Not read yet"
    }

    private func updateLine(_ update: AgentUpdate) -> String {
        versionMessage(verdict) ?? "The agent is older than this app (\(update.target))"
    }

    private func startUpdate(_ update: AgentUpdate) {
        updateProblem = nil
        let title = "Update the agent to \(update.target.tag)"
        guard update.preContract else {
            Task { await runner.run(.ctl(.update(tag: update.target.tag)), title: title) }
            return
        }
        preparingUpdate = true
        Task {
            let prepared = await BootstrapUpdate.prepare(status: status, version: update.target)
            preparingUpdate = false
            switch prepared {
            case .success(let plan):
                pendingRun = ConfirmedRun(
                    confirm: CommandConfirm(
                        title: "Update the agent to \(update.target.tag)?",
                        intro: "This agent has no JSON commands. The app runs this once: it installs the "
                            + "release from where the agent was installed from, then rewrites the hooks and "
                            + "the LaunchAgents:",
                        command: plan.command,
                        downloads: plan.downloads,
                        confirm: "Update"
                    ),
                    command: .shell(script: plan.command),
                    title: title
                )
            case .failure(let problem):
                updateProblem = problem.message
            }
        }
    }

    // MARK: Repair and install

    private var repairSection: some View {
        Section {
            LabeledContent {
                Button("Repair", action: repair)
                    .disabled(locked)
                    .lockedHelp(locked)
            } label: {
                Text("Repair install")
                Text(
                    "Rewrites the hooks in ~/.claude/settings.json (backup first), the fast hook and the "
                        + "LaunchAgents. Safe to run again."
                )
            }
        }
    }

    private func repair() {
        Task { await runner.run(AgentActions.repair(status.wm), title: "Repair the install") }
    }

    private func installWatchdog() {
        guard let command = AgentActions.installWatchdog(status.wm) else { return }
        pendingRun = ConfirmedRun(confirm: .installLaunchAgents, command: command, title: "Install the watchdog")
    }

    /// The agent writes a contract this app cannot read: say so and how to update the app.
    private var newerAgentSection: some View {
        Section("Version") {
            Label(VersionCheck.newerAgentMessage, systemImage: "exclamationmark.circle")
            AppUpdateLines(version: nil)
        }
    }

    private var missingSection: some View {
        Section {
            LabeledContent {
                Button("Open Panel") {
                    NSWorkspace.shared.open(AppIdentity.builtInServer.appending(path: "machines"))
                }
            } label: {
                Text(WmOutcome.notFound.problem ?? "")
                Text("Copy the install line from the panel's Add machine dialog")
            }
        }
    }

    // MARK: Actions from elsewhere

    /// An action another surface asked this tab to start: Update agent, Repair, Install watchdog.
    private func take(_ action: SettingsAction?) {
        guard router.tab == .agent else { return }
        switch action {
        case .updateAgent?:
            _ = router.takeAction()
            guard let update = versionActions.update else { return }
            if locked {
                updateProblem = ActionRunner.busyMessage
            } else {
                startUpdate(update)
            }
        case .repair?:
            _ = router.takeAction()
            // A locked runner refuses this run in the output sheet, so the owner sees why.
            if status.availability == .ready { repair() }
        case .installWatchdog?:
            _ = router.takeAction()
            if status.availability == .ready { installWatchdog() }
        default:
            break
        }
    }
}
