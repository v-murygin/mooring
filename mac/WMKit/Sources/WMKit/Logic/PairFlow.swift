import Foundation
import Observation

/// The Pair sheet's values and its one action. A link only fills the values; `pair()`, run by
/// the owner's click, is the only path to `wm pair`. The code stays in memory and goes with
/// `reset()`.
@MainActor
@Observable
public final class PairFlow {
    public static let lookingForWmMessage = "Looking for mooring"
    public static let wmMissingMessage =
        "Install the agent first: copy the install line from the same panel dialog"

    public var code = ""
    public var usesOtherServer = false
    public var otherServer = AppIdentity.builtInServer.absoluteString
    /// The values came from a pairing link.
    public private(set) var fromLink = false
    /// The last link that filled nothing, until the next link or `dismissLinkRefusal()`.
    public private(set) var linkRefusal: PairLinkRefusal?
    public var pairing: Bool { status.pairRunning }
    /// Why the last Pair failed.
    public private(set) var failure: String?
    /// The last pairing that worked, until `reset()`.
    public private(set) var paired: PairAnswer?

    @ObservationIgnored private let status: StatusStore
    @ObservationIgnored private let runner: ActionRunner
    @ObservationIgnored private let recheck: Duration
    @ObservationIgnored private let launcher: @MainActor () -> LauncherChoice
    @ObservationIgnored private let blocked: @MainActor () -> Bool

    /// The last pairing's follow-up did not run: macOS blocks the agent in Login Items.
    public private(set) var followUpBlocked = false

    /// `launcher` names the launcher a new install of the LaunchAgents uses; `blocked` is true while
    /// macOS blocks the agent in Login Items.
    public init(
        status: StatusStore, runner: ActionRunner, recheck: Duration = RefreshCadence.toolsRescan,
        launcher: @escaping @MainActor () -> LauncherChoice = { .keep },
        blocked: @escaping @MainActor () -> Bool = { false }
    ) {
        self.status = status
        self.runner = runner
        self.recheck = recheck
        self.launcher = launcher
        self.blocked = blocked
    }

    /// What Pair sends, once the code is a pairing code and the server is a URL.
    public var draft: PairDraft? {
        guard let code = PairLink.code(code) else { return nil }
        guard usesOtherServer else { return PairDraft(server: AppIdentity.builtInServer, code: code) }
        let text = otherServer.trimmingCharacters(in: .whitespaces)
        guard let server = URL(string: text), server.scheme != nil, server.host() != nil else { return nil }
        return PairDraft(server: server, code: code)
    }

    public var title: String {
        if fromLink {
            return "Pair this Mac with \(draft?.server.host() ?? AppIdentity.builtInServer.host() ?? "")?"
        }
        return status.wm?.paired == true ? "Pair this Mac again" : "Pair this Mac"
    }

    static let newCodeNote = " A new code pairs it as the machine you created in the panel; the old entry "
        + "stays in the panel until you remove it there."

    /// Said before the sheet while this Mac is paired.
    public var warning: String? {
        guard let wm = status.wm, wm.paired else { return nil }
        let machine = wm.machineId.map { "This Mac is paired as machine \($0)." } ?? "This Mac is paired."
        return machine + Self.newCodeNote
    }

    /// Said before the sheet while wm has not told whether this Mac is paired.
    public static let mayBePairedWarning = "This Mac may already be paired: mooring has not answered yet."
        + newCodeNote

    /// The warning the last `start()` chose to show; nil when it chose the sheet.
    public private(set) var startWarning: String?

    public var waitingForWm: Bool { status.availability == .missing }

    /// wm has not answered yet since the app started.
    public var lookingForWm: Bool { status.availability == .unknown }

    /// Why Pair is off although the values may be complete. The pairing on its way says so itself.
    public var blocker: String? {
        switch status.availability {
        case .missing: return Self.wmMissingMessage
        case .unknown: return Self.lookingForWmMessage
        case .preContract: return WmOutcome.preContract.problem
        case .newerContract: return VersionCheck.newerAgentMessage
        case .ready: break
        }
        return pairing ? nil : runner.lockReason
    }

    public var canPair: Bool { draft != nil && blocker == nil && !pairing }

    /// What runs after a pairing that worked; nil while it would load the jobs behind the owner's
    /// Login Items switch.
    public var followUp: WmCommand? {
        let agent = status.wm?.jobs.agent
        return ConnectFollowUp.next(
            jobs: agent, running: PairFollowUp.running(agent), launcher: launcher(), blocked: blocked()
        )
    }

    /// How pairing opens: with the Pair-again warning while this Mac is paired, else the sheet.
    public enum Start: Equatable, Sendable {
        case warning
        case sheet
    }

    /// Chooses how pairing opens. Before wm's first answer whether this Mac is paired is not known
    /// yet, so the choice waits for that answer; with none, the warning shows anyway.
    public func start() async -> Start {
        if status.wm == nil, status.availability == .unknown {
            await status.refresh()
        }
        if status.wm == nil, status.availability == .unknown {
            startWarning = Self.mayBePairedWarning
        } else {
            startWarning = warning
        }
        return startWarning == nil ? .sheet : .warning
    }

    /// Fills the values from a pairing link; a link that is refused fills nothing.
    public func receive(_ url: URL) {
        switch PairLink.parse(url) {
        case .success(let draft):
            linkRefusal = nil
            failure = nil
            fromLink = true
            usesOtherServer = false
            otherServer = draft.server.absoluteString
            code = draft.code
        case .failure(let refusal):
            linkRefusal = refusal
        }
    }

    public func dismissLinkRefusal() {
        linkRefusal = nil
    }

    /// Runs `wm pair` with the values; the code goes to wm as one argument.
    public func pair() async -> RunResult {
        guard let draft, canPair else {
            return RunResult(ok: false, exit: nil, message: blocker ?? "Enter the code from the panel")
        }
        guard let client = status.wmClient() else {
            return RunResult(ok: false, exit: nil, message: WmOutcome.notFound.problem)
        }
        status.pairRunning = true
        failure = nil
        followUpBlocked = false
        status.noteOwnerAction()
        let outcome = await client.run(.pair(code: draft.code, server: draft.server.absoluteString))
        status.pairRunning = false
        let exit: Int? = if case .answer(_, let code) = outcome { Int(code) } else { nil }
        switch outcome.reply(PairAnswer.self) {
        case .ok(let answer):
            paired = answer
            code = ""
            return RunResult(ok: true, exit: exit, message: "Paired as machine \(answer.machineId)")
        case let reply:
            failure = reply.message
            return RunResult(ok: false, exit: exit, message: reply.message)
        }
    }

    /// The install, start or restart that makes the agent use the new pairing, shown in the
    /// Connection tab.
    public func runFollowUp() async -> RunResult {
        guard let command = followUp else {
            followUpBlocked = true
            return RunResult(ok: false, exit: nil, message: LoginItemsText.blocked, refused: true)
        }
        followUpBlocked = false
        return await runner.run(command, key: .connection, title: PairFollowUp.title(command))
    }

    /// Looks for wm again every few seconds while it is missing.
    public func watchForWm() async {
        while waitingForWm, !Task.isCancelled {
            try? await Task.sleep(for: recheck)
            guard !Task.isCancelled else { return }
            await status.refresh()
        }
    }

    /// The sheet closed: the values go.
    public func reset() {
        code = ""
        usesOtherServer = false
        otherServer = AppIdentity.builtInServer.absoluteString
        fromLink = false
        failure = nil
        paired = nil
    }
}
