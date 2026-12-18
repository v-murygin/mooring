import ServiceManagement
import SwiftUI
import WMKit

struct AgentTab: View {
    @Environment(StatusStore.self) private var status
    @Environment(ActionRunner.self) private var runner
    @Environment(SettingsRouter.self) private var router
    @Environment(LauncherStore.self) private var launcher

    @State private var asking: AgentConfirm?
    @State private var ctlResult: CtlResult?
    @State private var pendingRun: ConfirmedRun?
    @State private var loginItems = LoginItemsSwitching()
    @State private var updateProblem: String?

    @State private var ctlFrom: CtlOrigin?
    /// Counts the times the watchdog's file went past its stale limit while the tab showed, so a
    /// Start or Stop taken from it goes then, with nothing else changing.
    @State private var watchdogAged = 0

    /// The end of the last Start, Stop or Restart from this tab.
    private struct CtlResult: Equatable {
        let ok: Bool
        let text: String
        let followUp: AgentFollowUp?
        let origin: CtlOrigin
    }

    /// The section whose button ran a `wm ctl`: its line shows there.
    private enum CtlOrigin {
        case run
        case fuse
        case watchdog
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
                    lockReason: bootstrapReason,
                    startReason: startReason,
                    onInstall: installWatchdog,
                    onStart: { Task { await ctl(.start, from: .watchdog) } }
                ) {
                    ctlLine(.watchdog)
                    RunProgressRow(key: .agent(.installWatchdog))
                }
                LoginItemsSection(lockReason: lockReason, switching: $loginItems)
                builtInSection
                // General has the versions; here only when the agent needs a restart or an update.
                if versionNeedsYou {
                    versionSection
                }
                repairSection
                RootsEditor(lockReason: lockReason, restartTitle: restartTitle, onRestart: restart)
            }
        }
        .formStyle(.grouped)
        .settingsPane()
        .confirmsRun($pendingRun)
        .hostsLoginItemsSwitch($loginItems, lockReason: lockReason)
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
        .task(id: status.watchdog?.writtenAt) {
            guard let written = status.watchdog?.writtenAt else { return }
            let left = written.addingTimeInterval(HealthRules.staleWatchdogSeconds + 1).timeIntervalSince(status.now())
            guard left > 0 else { return }
            try? await Task.sleep(for: .seconds(left))
            if !Task.isCancelled { watchdogAged += 1 }
        }
        .task(id: ctlResult) {
            // A success line goes after a while; a failure stays until the next action.
            guard ctlResult?.ok == true else { return }
            try? await Task.sleep(for: .seconds(5))
            if !Task.isCancelled { ctlResult = nil }
        }
    }

    private var locked: Bool { runner.actionsLocked }
    private var lockReason: String? { runner.lockReason }

    /// Why Start, Update Agent, Repair and Install Watchdog wait: macOS blocks the jobs in Login
    /// Items, or another action runs.
    private var bootstrapReason: String? { launcher.bootstrapReason(lockReason: lockReason) }

    /// Why Start waits: as `bootstrapReason`, or launchd's answer is unknown (a newer agent still takes it).
    private var startReason: String? {
        bootstrapReason ?? (runControls == .toggle(.unknown) ? MenuAgentItems.unknownLine : nil)
    }

    // MARK: Run

    private var runSection: some View {
        Section {
            runRow
            ctlLine(.run)
        }
    }

    private static let stoppedNote =
        "Stopped stays stopped across restarts until you start it here, in the panel or in Telegram."

    /// One row: the switch (or Start and Stop for a newer agent) with Restart beside it; the job's
    /// state and the note about stopping are its help.
    @ViewBuilder
    private var runRow: some View {
        LabeledContent {
            HStack(spacing: 10) {
                if runState != .unknown || runControls == .startStop {
                    // Restart needs a job known to run, as in the menu; a newer agent still takes it.
                    Button(restartTitle, action: restart)
                        .disabled(locked || runControls == .toggle(.off) || runControls == .toggle(.unknown))
                        .help(lockReason ?? "Sessions keep running; the panel reconnects in a few seconds.")
                }
                runControl
            }
        } label: {
            Text("Run the agent")
        }
        .help(runControls == .startStop ? Self.stoppedNote : jobText + ". " + Self.stoppedNote)
    }

    @ViewBuilder
    private var runControl: some View {
        if runControls == .startStop {
            Button("Start") { Task { await ctl(.start) } }
                .disabled(bootstrapReason != nil)
                .lockedHelp(bootstrapReason)
            Button("Stop…") { perform(AgentActions.setRunning(false)) }
                .disabled(locked)
                .lockedHelp(lockReason)
        } else if runState == .unknown {
            Text("Unknown")
                .foregroundStyle(.secondary)
            Button("Try Again") { Task { await status.refreshAfterAction() } }
                .disabled(status.refreshing)
        } else {
            Toggle("Run the agent", isOn: Binding(get: { runState == .on }, set: { perform(AgentActions.setRunning($0)) }))
                .labelsHidden()
                .toggleStyle(.switch)
                .controlSize(.mini)
                // Off, the switch starts the agent; on, it stops it, which the block never holds back.
                .disabled(runState == .on ? locked : bootstrapReason != nil)
                .lockedHelp(runState == .on ? lockReason : bootstrapReason)
        }
    }

    /// The job as the menu reads it: `wm status`, else the watchdog's last pass.
    private var runState: AgentRunState {
        _ = watchdogAged
        return AgentActions.runState(wm: status.wm, watchdog: status.watchdog, now: status.now())
    }

    private var runControls: AgentRunControls {
        AgentActions.runControls(availability: status.availability, run: runState)
    }

    private var restartTitle: String { restartAsks ? "Restart…" : "Restart" }

    private var restartAsks: Bool {
        if case .confirm = AgentActions.restart(agent: status.agent) { true } else { false }
    }

    private var jobText: String {
        guard let job = status.wm?.jobs.agent else { return "Not read yet" }
        // launchctl did not answer wm: the watchdog's last pass says it, and the row says so.
        let fromWatchdog = AgentActions.runState(job) == .unknown && runState != .unknown
        let probe = fromWatchdog ? status.watchdog?.agent : nil
        let source = fromWatchdog ? " (the watchdog's last reading)" : ""
        switch runState {
        case .unknown:
            return "Unknown - launchctl did not answer in time"
        case .off:
            if !job.plist { return "Not installed" }
            return ((probe?.enabled ?? job.enabled) == false ? "Stopped by you" : "Not loaded") + source
        case .on:
            let pid = AgentActions.pidText(launchd: probe?.pid ?? job.pid, agent: status.agent)
            switch probe?.running ?? job.running {
            case true?: return (pid.map { "Running, " + $0 } ?? "Running") + source
            case false?: return "Loaded, not running" + source
            case nil: return "Loaded; whether it runs is unknown" + source
            }
        }
    }

    /// Where the line of a `wm ctl` shows: beside the button that ran it, else in the Run section;
    /// the fuse's section goes once the agent has started.
    private func place(_ origin: CtlOrigin?) -> CtlOrigin {
        switch origin {
        case .fuse? where status.wm?.fuse.tripped != true: .run
        case let origin?: origin
        case nil: .run
        }
    }

    /// The `wm ctl` on its way, or how the last one ended, with the one button that helps.
    @ViewBuilder
    private func ctlLine(_ section: CtlOrigin) -> some View {
        if let action = status.ctlRunning {
            if place(ctlFrom) == section {
                HStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.small)
                    Text(running(action))
                        .foregroundStyle(.secondary)
                }
            }
        } else if let result = ctlResult, place(result.origin) == section {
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
                followUpButton(result.followUp, origin: result.origin)
            }
        }
    }

    @ViewBuilder
    private func followUpButton(_ followUp: AgentFollowUp?, origin: CtlOrigin) -> some View {
        switch followUp {
        case .start?:
            Button("Start") { Task { await ctl(.start, from: origin) } }
                .disabled(bootstrapReason != nil)
                .lockedHelp(bootstrapReason)
        case .tryAgain(let action)?:
            Button("Try Again") { Task { await ctl(action, from: origin) } }
                .disabled(locked)
        case .openLoginItems?:
            Button(LoginItemsText.openLoginItems) { SMAppService.openSystemSettingsLoginItems() }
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

    private func ctl(_ action: CtlAction, from origin: CtlOrigin = .run) async {
        if let lockReason {
            ctlResult = CtlResult(ok: false, text: lockReason, followUp: nil, origin: origin)
            return
        }
        ctlResult = nil
        ctlFrom = origin
        let outcome = await status.ctl(action)
        ctlFrom = nil
        switch outcome.reply(CtlAnswer.self) {
        case .ok:
            ctlResult = CtlResult(ok: true, text: AgentActions.done(action), followUp: nil, origin: origin)
        case .failed(let failure):
            ctlResult = CtlResult(
                ok: false, text: AgentActions.failureText(failure), followUp: AgentActions.followUp(failure, after: action),
                origin: origin
            )
        case let reply:
            ctlResult = CtlResult(ok: false, text: reply.message ?? "", followUp: nil, origin: origin)
        }
    }

    // MARK: Fuse

    private func fuseSection(_ fuse: Fuse) -> some View {
        Section {
            LabeledContent {
                Button("Clear and Start") { Task { await ctl(.start, from: .fuse) } }
                    .disabled(startReason != nil)
                    .lockedHelp(startReason)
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
            ctlLine(.fuse)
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

    private var versionNeedsYou: Bool {
        let actions = versionActions
        return actions.restartToRunTitle != nil || actions.update != nil || versionMessage(verdict) != nil
            || updateProblem != nil || runner.progress(for: .agent(.updateAgent)) != nil
    }

    private var versionSection: some View {
        let actions = versionActions
        let verdict = verdict
        return Section {
            LabeledContent("Version") {
                Text(versionsLine)
                    .textSelection(.enabled)
            }
            if case .appOlder = verdict, let message = versionMessage(verdict) {
                Label(message, systemImage: "exclamationmark.circle")
                    .foregroundStyle(.secondary)
            }
            if case .agentOlder(_, preContract: true) = verdict, let message = versionMessage(verdict) {
                Label(message, systemImage: "exclamationmark.circle")
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let title = actions.restartToRunTitle {
                LabeledContent {
                    Button(restartAsks ? title + "…" : title, action: restart)
                        .disabled(locked)
                        .lockedHelp(lockReason)
                } label: {
                    Text("A newer agent is installed")
                }
                .help("The agent still runs the version it started with.")
            }
            if let update = actions.update {
                LabeledContent {
                    // An update reloads an enabled job that is not loaded: never behind the Login Items switch.
                    Button(update.title) { startUpdate(update) }
                        .disabled(bootstrapReason != nil)
                        .lockedHelp(bootstrapReason)
                } label: {
                    Text(updateLine(update))
                }
                if let problem = updateProblem {
                    Label(problem, systemImage: "xmark.octagon.fill")
                        .symbolRenderingMode(.multicolor)
                        .font(.callout)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            // Outside the update row, so the result stays once the agent is up to date.
            RunProgressRow(key: .agent(.updateAgent))
        }
    }

    /// The running agent and the one on disk, once when they are the same.
    private var versionsLine: String {
        if let running = status.agent?.agentVersion, running == status.wm?.wmVersion {
            return "Agent \(running)"
        }
        return "Running \(runningVersion) · \(status.cliName) on disk \(onDiskVersion)"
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
        Task { await runner.run(.ctl(.update(tag: update.target.tag)), key: .agent(.updateAgent), title: title) }
    }

    // MARK: The built-in agent

    /// Shown only while another install runs: a switch to the agent this app carries.
    @ViewBuilder private var builtInSection: some View {
        let home = FileManager.default.homeDirectoryForCurrentUser
        if case .other(let located) = status.builtInUse(appBundle: Bundle.main.bundleURL), status.builtIn != nil {
            Section {
                LabeledContent {
                    Button(BuiltInAgent.switchTitle, action: useBuiltIn)
                        .disabled(bootstrapReason != nil)
                        .lockedHelp(bootstrapReason)
                } label: {
                    Text("Built-in agent")
                    Text(BuiltInAgent.otherLine(located, home: home))
                }
                RunProgressRow(key: .agent(.useBuiltIn))
            }
        }
    }

    private func useBuiltIn() {
        Task {
            await runner.run(
                AgentActions.repair(status.wm), key: .agent(.useBuiltIn), title: "Switch to the built-in agent",
                builtIn: true
            )
        }
    }

    // MARK: Repair and install

    private var repairSection: some View {
        Section {
            LabeledContent {
                Button("Repair", action: repair)
                    .disabled(bootstrapReason != nil)
                    .lockedHelp(bootstrapReason)
            } label: {
                Text("Repair install")
            }
            .help(
                "Rewrites the hooks in ~/.claude/settings.json (backup first), the fast hook and the "
                    + "LaunchAgents. Safe to run again."
            )
            RunProgressRow(key: .agent(.repair))
        }
    }

    private func repair() {
        Task { await runner.run(AgentActions.repair(status.wm), key: .agent(.repair), title: "Repair the install") }
    }

    private func installWatchdog() {
        guard let command = AgentActions.installWatchdog(status.wm) else { return }
        pendingRun = ConfirmedRun(
            confirm: .installLaunchAgents(cli: status.cliName), command: command, key: .agent(.installWatchdog),
            title: "Install the watchdog"
        )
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
            if let reason = bootstrapReason {
                updateProblem = reason
            } else {
                startUpdate(update)
            }
        case .repair?:
            _ = router.takeAction()
            // A locked runner refuses this run in the Repair row, so the owner sees why; the Login
            // Items block leaves the button off with its reason.
            if status.availability == .ready, !launcher.blocked { repair() }
        case .installWatchdog?:
            _ = router.takeAction()
            if status.availability == .ready, !launcher.blocked { installWatchdog() }
        default:
            break
        }
    }
}
