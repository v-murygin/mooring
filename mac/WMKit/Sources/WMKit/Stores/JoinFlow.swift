import Foundation
import Observation

/// Where the Connect sheet is.
public enum JoinState: Equatable, Sendable {
    case editing
    /// The request is in the panel; `endsAt` is core's end of it.
    case waiting(fingerprint: String, endsAt: Date, reachable: Bool)
    case connected(name: String)
    case denied
    case expired
    case failed(String)
    /// core takes no connect requests: only a code pairs this Mac.
    case unsupported(String)

    /// The button Return presses.
    public var defaultButton: JoinButton {
        switch self {
        case .editing, .failed: .askToConnect
        case .unsupported: .pairWithCode
        case .waiting: .openPanel
        case .connected, .denied: .done
        case .expired: .askAgain
        }
    }
}

public enum JoinButton: Equatable, Sendable {
    case askToConnect
    case pairWithCode
    case openPanel
    case done
    case askAgain

    public var title: String {
        switch self {
        case .askToConnect: "Ask to Connect"
        case .pairWithCode: "Pair with a Code Instead…"
        case .openPanel: "Open Panel"
        case .done: "Done"
        case .askAgain: "Ask Again"
        }
    }
}

/// The button that connects this Mac in Settings > Connection.
public enum ConnectOffer: Equatable, Sendable {
    case connect
    case connectAgain
    /// An agent before `mooring join`: the code path only.
    case code

    public static func evaluate(_ wm: WmStatus?) -> ConnectOffer {
        guard let wm, Capabilities.from(wm).join else { return .code }
        return wm.paired ? .connectAgain : .connect
    }

    public var title: String {
        switch self {
        case .connect: "Connect…"
        case .connectAgain: "Connect Again…"
        case .code: "Pair with a Code…"
        }
    }
}

/// The Connect sheet's sentences.
public enum JoinText {
    public static let denied = "The request was denied in the panel."
    public static let expired = "Nobody approved the request in time."

    public static func waiting(name: String, endsAt: Date, timeZone: TimeZone = .current) -> String {
        "In the panel, approve \u{201C}New Mac \(name) wants to connect\u{201D} - only if it shows the same "
            + "code. This request ends at \(Ages.clock(endsAt, timeZone: timeZone))."
    }

    public static func unreachable(host: String) -> String {
        "Cannot reach \(host) - still trying"
    }

    public static func connected(name: String) -> String {
        "Connected as \(name)"
    }

    /// What VoiceOver says when the sheet's state changes; nil when nothing new happened.
    public static func announcement(from old: JoinState, to new: JoinState, host: String) -> String? {
        switch (old, new) {
        case (.waiting(_, _, true), .waiting(_, _, false)): unreachable(host: host)
        case (.waiting, .waiting): nil
        case (_, .waiting(let fingerprint, _, _)): "Code " + spelled(fingerprint)
        case (_, .connected(let name)): connected(name: name)
        case (_, .denied): denied
        case (_, .expired): expired
        case (_, .failed(let message)), (_, .unsupported(let message)): message
        case (_, .editing): nil
        }
    }

    /// The code one symbol at a time, for VoiceOver.
    public static func spelled(_ fingerprint: String) -> String {
        fingerprint.split(separator: "-")
            .map { $0.map(String.init).joined(separator: " ") }
            .joined(separator: ", ")
    }
}

/// The Connect sheet's values and its run of `mooring join`: ask, wait for the owner's answer in
/// the panel, then start the agent again with the new pairing in the Connection tab. mooring keeps
/// the secret; the app only shows the code mooring printed.
@MainActor
@Observable
public final class JoinFlow {
    public private(set) var state: JoinState = .editing
    public var name = ""
    public var usesOtherServer = false
    public var otherServer = AppIdentity.builtInServer.absoluteString
    /// A `mooring join` is on its way.
    public private(set) var asking = false
    /// The join or the follow-up after it is on its way.
    public private(set) var isRunning = false
    /// The last connect's follow-up did not run: macOS blocks the agent in Login Items.
    public private(set) var followUpBlocked = false
    /// The server and name of the last request.
    public private(set) var requestServer: URL?
    public private(set) var requestName: String?

    @ObservationIgnored private let status: StatusStore
    @ObservationIgnored private let runner: ActionRunner
    @ObservationIgnored private let computerName: @MainActor () -> String
    @ObservationIgnored private let launcher: @MainActor () -> LauncherChoice
    @ObservationIgnored private let blocked: @MainActor () -> Bool
    @ObservationIgnored private var cancelling = false
    @ObservationIgnored private var stop: (@Sendable () async -> Void)?
    @ObservationIgnored private var endWaiters: [CheckedContinuation<Void, Never>] = []

    /// `launcher` names the launcher a new install of the LaunchAgents uses; `blocked` is true while
    /// macOS blocks the agent in Login Items.
    public init(
        status: StatusStore, runner: ActionRunner, computerName: @escaping @MainActor () -> String,
        launcher: @escaping @MainActor () -> LauncherChoice = { .keep },
        blocked: @escaping @MainActor () -> Bool = { false }
    ) {
        self.status = status
        self.runner = runner
        self.computerName = computerName
        self.launcher = launcher
        self.blocked = blocked
    }

    /// The server the request goes to, once it is a URL.
    public var server: URL? {
        guard usesOtherServer else { return AppIdentity.builtInServer }
        let text = otherServer.trimmingCharacters(in: .whitespaces)
        guard let server = URL(string: text), server.scheme != nil, server.host() != nil else { return nil }
        return server
    }

    public var nameCheck: NameCheck { NameRule.check(name, current: nil) }

    /// Why Ask to Connect is off although the values may be complete.
    public var blocker: String? {
        switch status.availability {
        case .missing: return PairFlow.wmMissingMessage
        case .unknown: return PairFlow.lookingForWmMessage
        case .preContract: return WmOutcome.preContract.problem
        case .newerContract: return VersionCheck.newerAgentMessage
        case .ready: break
        }
        return asking ? nil : runner.lockReason
    }

    public var canAsk: Bool {
        guard case .ok = nameCheck else { return false }
        return server != nil && blocker == nil && !asking
    }

    /// Said before the sheet while this Mac is paired.
    public var warning: String? {
        guard let wm = status.wm, wm.paired else { return nil }
        let machine = wm.machineId.map { "This Mac is connected as machine \($0)." } ?? "This Mac is connected."
        return machine + " Connecting again makes it the machine you approve; the old entry stays in the "
            + "panel until you remove it there."
    }

    /// What runs after the panel approved this Mac; nil while it would load the jobs behind the
    /// owner's Login Items switch.
    public var followUp: WmCommand? {
        let agent = status.wm?.jobs.agent
        return ConnectFollowUp.next(
            jobs: agent, running: PairFollowUp.running(agent), launcher: launcher(), blocked: blocked()
        )
    }

    /// The host the request waits on, as the sheet names it.
    public var requestHost: String {
        (requestServer ?? server ?? AppIdentity.builtInServer).host() ?? ""
    }

    /// `<server>/machines`, where the request shows.
    public var panelURL: URL {
        (requestServer ?? server ?? AppIdentity.builtInServer).appending(path: "machines")
    }

    /// The sheet opens: the Computer Name, the built-in server, nothing asked yet.
    public func reset() {
        guard !asking else { return }
        state = .editing
        name = computerName()
        usesOtherServer = false
        otherServer = AppIdentity.builtInServer.absoluteString
        requestServer = nil
        requestName = nil
    }

    /// Asks with the sheet's values.
    public func ask() async {
        guard canAsk, let server, case .ok(let name) = nameCheck else { return }
        await start(server: server, name: name)
    }

    /// Ask Again is on once a request ended and nothing else holds the agent.
    public var canAskAgain: Bool {
        requestServer != nil && requestName != nil && blocker == nil && !isRunning
    }

    /// Asks again with the values of the request that ended.
    public func askAgain() async {
        guard canAskAgain, let requestServer, let requestName else { return }
        await start(server: requestServer, name: requestName)
    }

    /// Runs `mooring join` to its end; on approval the agent starts again with the new pairing.
    public func start(server: URL, name: String) async {
        guard !isRunning else { return }
        guard let client = status.wmClient() else {
            state = .failed(WmOutcome.notFound.problem ?? "")
            return
        }
        let command = WmCommand.join(server: server, name: name)
        isRunning = true
        asking = true
        followUpBlocked = false
        cancelling = false
        requestServer = server
        requestName = name
        stop = { await client.cancel(joinKey: command.joinKey) }
        status.pairRunning = true
        status.noteOwnerAction()
        var last: JoinEvent?
        var end: WmOutcome = .cancelled
        for await item in client.stream(command) {
            switch item {
            // The first done line is the answer; nothing after it counts.
            case .join where last != nil:
                break
            case .join(.request(_, let fingerprint, let expiresAt, let named)):
                requestServer = URL(string: named) ?? server
                state = .waiting(fingerprint: fingerprint, endsAt: expiresAt, reachable: true)
            case .join(.waiting(let reachable)):
                if case .waiting(let fingerprint, let endsAt, _) = state {
                    state = .waiting(fingerprint: fingerprint, endsAt: endsAt, reachable: reachable)
                }
            case .join(let event):
                last = event
            case .end(let outcome):
                end = outcome
            case .event, .text:
                break
            }
        }
        status.pairRunning = false
        state = ended(last, end, name: name)
        asking = false
        stop = nil
        if case .connected = state {
            if let followUp {
                await runner.run(followUp, key: .connection, title: PairFollowUp.title(followUp))
            } else {
                followUpBlocked = true
            }
        }
        isRunning = false
        endWaiters.forEach { $0.resume() }
        endWaiters = []
    }

    /// Stops the request: SIGTERM, and mooring withdraws it from the panel.
    public func cancel() {
        guard asking, let stop else { return }
        cancelling = true
        Task { await stop() }
    }

    /// Cancels the request and waits until mooring has withdrawn it. A request approved meanwhile
    /// ends connected, and this waits for its follow-up too, so the agent never keeps the old pairing.
    public func withdraw() async {
        guard isRunning else { return }
        cancel()
        await withCheckedContinuation { endWaiters.append($0) }
    }

    private func ended(_ last: JoinEvent?, _ end: WmOutcome, name: String) -> JoinState {
        if case .done(let ok, _, let named, let error)? = last {
            if ok { return .connected(name: named ?? name) }
            // The app stopped it after its time-out: mooring's done line would say "Stopped by you".
            if case .timedOut = end { return .failed(end.problem ?? "") }
            switch error?.code {
            case "join_denied": return .denied
            case "join_expired": return .expired
            case "join_unsupported": return .unsupported(error?.message ?? "")
            case ActionRunner.stoppedCode where cancelling: return .editing
            default: return .failed(error?.message ?? WmOutcome.malformed("no reason").problem ?? "")
            }
        }
        if cancelling, end == .cancelled { return .editing }
        guard case .answer(_, let exit) = end else { return .failed(end.problem ?? "") }
        // An answer before the stream began, such as a server that is not a URL.
        switch end.reply(Answered.self) {
        case .ok: return .failed(WmOutcome.malformed("no done line (exit \(exit))").problem ?? "")
        case let reply: return .failed(reply.message ?? "")
        }
    }

    private struct Answered: Decodable, Sendable {}
}
