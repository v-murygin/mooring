import AppKit
import Observation
import os
import ServiceManagement
import WMKit

/// What the menu bar menu and the Dock menu do: start, stop and restart the agent, open the
/// panel, Settings or a session in Terminal. A native menu closes on a click, so a failed
/// action is kept here and shown in the menu the next time it opens.
@MainActor
@Observable
final class MenuCommands {
    static let quitTitle = "Quit \(AppIdentity.name)"
    /// How long a failed action's line stays in the menu.
    static let failureShownFor: TimeInterval = 300

    private(set) var failure: String?
    /// A Stop or Restart question is up; the items wait so a second one cannot queue.
    private(set) var confirming = false
    @ObservationIgnored private var failedAt: Date?

    @ObservationIgnored private let environment: AppEnvironment
    @ObservationIgnored private let status: StatusStore
    @ObservationIgnored private let runner: ActionRunner
    @ObservationIgnored private let tools: ToolsStore
    @ObservationIgnored private let opener: SettingsOpener
    @ObservationIgnored private let router: SettingsRouter
    @ObservationIgnored private let switcher: AccountSwitcher
    @ObservationIgnored private let launcher: LauncherStore
    @ObservationIgnored private var tracker: MenuTracker?
    /// The menu that tracks now, until it is known not to be the menu bar menu.
    @ObservationIgnored private weak var tracked: NSMenu?

    init(
        environment: AppEnvironment, status: StatusStore, runner: ActionRunner, tools: ToolsStore,
        opener: SettingsOpener, router: SettingsRouter, switcher: AccountSwitcher, launcher: LauncherStore
    ) {
        self.environment = environment
        self.status = status
        self.runner = runner
        self.tools = tools
        self.opener = opener
        self.router = router
        self.switcher = switcher
        self.launcher = launcher
    }

    /// Follows the menu bar menu opening and closing, and removes old attach files.
    func begin() {
        tracker = MenuTracker { [weak self] menu, open in self?.tracking(menu, open: open) }
        AttachScript.sweep(in: FileManager.default.temporaryDirectory, now: Date())
        ToolTerminalFile.sweep(in: FileManager.default.temporaryDirectory, now: Date())
    }

    // MARK: State the menus read

    /// Start, Stop and Restart wait while another action runs or its question is up, until the
    /// first reading, and without a wm that has `wm ctl`.
    var locked: Bool {
        runner.actionsLocked || confirming || agentItems == .unavailable
    }

    /// Start waits while macOS blocks the agent in Login Items: a start would turn the jobs back on
    /// behind the owner's switch until the next login.
    var startBlocked: Bool { launcher.blocked }

    var agentItems: MenuAgentItems {
        MenuAgentItems.evaluate(
            availability: status.availability, wm: status.wm, watchdog: status.watchdog, now: status.now()
        )
    }

    /// The last failed action, while it is recent.
    var recentFailure: String? {
        if let switchFailure = switcher.recentFailure { return switchFailure }
        guard let failure, let failedAt, Date().timeIntervalSince(failedAt) < Self.failureShownFor else {
            return nil
        }
        return failure
    }

    /// The account items wait while another action on the agent runs or a question is up.
    var accountSwitchLocked: Bool {
        runner.actionsLocked || confirming
    }

    /// Whether the agent can switch the active account and has accounts to switch between.
    var canSwitchAccounts: Bool {
        Capabilities.from(status.wm).accountSwitch && status.agent?.accounts?.accounts.isEmpty == false
    }

    /// The panel's address: the server this agent is paired with, else the built-in one. Only
    /// an https address is opened, never another scheme's handler.
    var server: URL {
        let text = status.agent?.server ?? status.wm?.server
        guard let url = text.flatMap(URL.init(string:)), url.scheme == "https", url.host() != nil else {
            return AppIdentity.builtInServer
        }
        return url
    }

    /// tmux as `wm tools` found it; nil until a scan found it.
    var tmuxPath: String? {
        tools.report?.tools.first { $0.id == "tmux" && $0.found }?.path
    }

    // MARK: Actions

    func openPanel() {
        NSWorkspace.shared.open(server)
    }

    func openSession(_ id: Int) {
        NSWorkspace.shared.open(server.appending(path: "sessions/\(id)"))
    }

    func showSettings(_ tab: SettingsTab? = nil, action: SettingsAction? = nil) {
        opener.show(tab ?? router.tab, action: action)
    }

    func choose(_ action: MenuAccountAction) {
        switch action {
        case .switchTo(let number, let name): switchAccount(number: number, name: name)
        case .openSettings: showSettings(.accounts)
        case .nothing: break
        }
    }

    /// Asks first: the switch changes the account of every Claude Code session on this Mac.
    func switchAccount(number: Int, name: String) {
        guard !confirming, !runner.actionsLocked, switcher.switching == nil else { return }
        let question = AccountSwitchText.confirm(
            name: name, autoRunning: status.agent?.accounts?.autoRunning == true
        )
        confirming = true
        // On the next turn of the main loop, once the menu has closed.
        DispatchQueue.main.async { [weak self] in
            let alert = NSAlert()
            alert.messageText = question.title
            alert.informativeText = question.message
            question.buttons.forEach { alert.addButton(withTitle: $0) }
            NSApp.activate(ignoringOtherApps: true)
            let answer = alert.runModal()
            self?.confirming = false
            if answer == .alertFirstButtonReturn, let switcher = self?.switcher {
                Task { await switcher.switchTo(number: number, name: name) }
            }
        }
    }

    func startAgent() {
        run(.start)
    }

    func stopAgent() {
        perform(AgentActions.setRunning(false))
    }

    func restartAgent() {
        perform(AgentActions.restart(agent: status.agent))
    }

    var restartAsks: Bool {
        if case .confirm = AgentActions.restart(agent: status.agent) { true } else { false }
    }

    func perform(_ action: MenuBannerAction) {
        switch action {
        case .settings(let tab, let settingsAction): showSettings(tab, action: settingsAction)
        case .ctl(.restart): restartAgent()
        case .ctl(let ctl): run(ctl)
        case .refresh: tryAgain()
        case .openLoginItems: SMAppService.openSystemSettingsLoginItems()
        }
    }

    /// Reads `wm status` again after launchd did not answer.
    func tryAgain() {
        Task { await status.refreshAfterAction() }
    }

    /// Writes the attach file and opens it with Terminal. A fixture never opens it: its tmux
    /// path would attach to this Mac's real sessions.
    func attach(_ id: Int) {
        guard let tmux = tmuxPath else { return }
        do {
            let url = try AttachScript.write(
                in: FileManager.default.temporaryDirectory, tmux: tmux, sessionID: id
            )
            guard case .live = environment else {
                Self.logger.info("attach file written, not opened in a fixture")
                return
            }
            let workspace = NSWorkspace.shared
            guard let terminal = workspace.urlForApplication(withBundleIdentifier: Self.terminal) else {
                fail("Attach failed: Terminal was not found")
                return
            }
            workspace.open(
                [url], withApplicationAt: terminal, configuration: NSWorkspace.OpenConfiguration()
            ) { [weak self] _, error in
                guard let error else { return }
                let message = error.localizedDescription
                Task { @MainActor in self?.fail("Attach failed: \(message)") }
            }
        } catch {
            fail("Attach failed: \(error.localizedDescription)")
        }
    }

    /// Writes the file that runs a tool's command by hand and opens it with Terminal; a fixture
    /// writes it and opens nothing. Answers why it could not, or nil.
    func openToolInTerminal(tool: String, action: String) -> String? {
        let failure = "Open in Terminal failed"
        do {
            guard let url = try tools.terminalFile(
                in: FileManager.default.temporaryDirectory, tool: tool, action: action
            ) else { return "\(failure): the command could not be written" }
            guard case .live = environment else { return nil }
            let workspace = NSWorkspace.shared
            guard let terminal = workspace.urlForApplication(withBundleIdentifier: Self.terminal) else {
                return "\(failure): Terminal was not found"
            }
            let logger = Self.logger
            workspace.open(
                [url], withApplicationAt: terminal, configuration: NSWorkspace.OpenConfiguration()
            ) { _, error in
                guard let error else { return }
                logger.error("Open in Terminal failed: \(error.localizedDescription)")
            }
            return nil
        } catch {
            return "\(failure): \(error.localizedDescription)"
        }
    }

    // MARK: Private

    private static let terminal = "com.apple.Terminal"
    private static let logger = Logger(
        subsystem: Bundle.main.bundleIdentifier ?? AppIdentity.bundleID, category: "menu"
    )

    private func run(_ action: CtlAction) {
        guard !locked, !(action == .start && startBlocked) else { return }
        failure = nil
        Task {
            let reply = await status.ctl(action).reply(CtlAnswer.self)
            let message: String? = if case .failed(let failure) = reply {
                AgentActions.failureText(failure)
            } else {
                reply.message
            }
            if let message {
                fail("\(Self.verb(action)) failed: \(message)")
            }
        }
    }

    private func fail(_ line: String) {
        failure = line
        failedAt = Date()
    }

    private static func verb(_ action: CtlAction) -> String {
        switch action {
        case .start: "Start"
        case .stop: "Stop"
        case .restart: "Restart"
        case .update: "Update"
        }
    }

    private func perform(_ step: AgentStep) {
        switch step {
        case .run(let action): run(action)
        case .confirm(let question): confirm(question)
        }
    }

    /// An alert the owner answers before the action runs. The action is the default button:
    /// the owner chose it a moment ago. Esc and Cmd-period cancel.
    private func confirm(_ question: AgentConfirm) {
        guard !confirming else { return }
        confirming = true
        // On the next turn of the main loop, once the menu has closed.
        DispatchQueue.main.async { [weak self] in
            let alert = NSAlert()
            alert.messageText = question.title
            alert.informativeText = question.message
            alert.addButton(withTitle: question.button)
            alert.addButton(withTitle: "Cancel")
            // An app without a Dock icon is not active after a menu bar click.
            NSApp.activate(ignoringOtherApps: true)
            let answer = alert.runModal()
            self?.confirming = false
            if answer == .alertFirstButtonReturn {
                self?.run(question.action)
            }
        }
    }

    /// SwiftUI fills the menu bar menu after it starts tracking, so whether a menu is that one
    /// is only known on the next turn of the main loop.
    private func tracking(_ menu: NSMenu, open: Bool) {
        guard open else {
            if tracked === menu {
                tracked = nil
                status.menuOpen = false
            }
            return
        }
        tracked = menu
        if case .fixture = environment {
            // A capture shows the appearance the fixture asked for, not the menu bar's.
            menu.appearance = NSApp.appearance
        }
        DispatchQueue.main.async { [weak self, weak menu] in
            guard let self, let menu, self.tracked === menu else { return }
            guard Self.isStatusMenu(menu) else {
                self.tracked = nil
                return
            }
            self.status.menuOpen = true
            if self.tools.report == nil, !self.tools.loading {
                Task { await self.tools.load() }
            }
        }
    }

    /// The menu bar menu is the only top-level menu with the Quit item: the app menu's Quit
    /// sits in a submenu of the main menu.
    private static func isStatusMenu(_ menu: NSMenu) -> Bool {
        menu.supermenu == nil && menu !== NSApp.mainMenu && menu.items.contains { $0.title == quitTitle }
    }
}

/// Tells when any menu of the app starts and stops tracking. AppKit posts both on the main thread.
@MainActor
private final class MenuTracker: NSObject {
    private let changed: (NSMenu, Bool) -> Void

    init(changed: @escaping (NSMenu, Bool) -> Void) {
        self.changed = changed
        super.init()
        let center = NotificationCenter.default
        center.addObserver(
            self, selector: #selector(began), name: NSMenu.didBeginTrackingNotification, object: nil
        )
        center.addObserver(
            self, selector: #selector(ended), name: NSMenu.didEndTrackingNotification, object: nil
        )
    }

    @objc private func began(_ note: Notification) {
        (note.object as? NSMenu).map { changed($0, true) }
    }

    @objc private func ended(_ note: Notification) {
        (note.object as? NSMenu).map { changed($0, false) }
    }
}

#if DEBUG
extension MenuCommands {
    /// Opens the menu bar menu as a click would, so a fixture run can capture it.
    static func openStatusMenuForCapture() {
        guard !captureScheduled else { return }
        captureScheduled = true
        // A run-loop timer, not the main queue: the menu's tracking loop runs inside this
        // call, and the main queue must stay free to deliver updates meanwhile.
        Timer.scheduledTimer(withTimeInterval: 1.5, repeats: false) { _ in
            MainActor.assumeIsolated {
                let button = NSApp.windows.lazy.compactMap { $0.contentView.flatMap(statusButton) }.first
                button?.performClick(nil)
            }
        }
    }

    private static var captureScheduled = false

    private static func statusButton(in view: NSView) -> NSStatusBarButton? {
        if let button = view as? NSStatusBarButton { return button }
        return view.subviews.lazy.compactMap(statusButton).first
    }
}
#endif
