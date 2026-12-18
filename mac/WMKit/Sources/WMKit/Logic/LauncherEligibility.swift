import Darwin
import Foundation

/// What the app offers about the agent's name in Login Items.
public enum LauncherOffer: Equatable, Sendable {
    /// Nothing to offer: no reading yet, no LaunchAgents, or this copy's launcher does not verify.
    case notOffered
    /// The jobs start mooring directly: switch them to this copy's launcher.
    case switchToLauncher
    /// The jobs start through another copy's launcher, at `other`.
    case useThisCopy(other: String)
    /// This copy is not directly in an Applications folder.
    case moveToApplications
    /// The agent on disk has no `install --launcher`.
    case agentTooOld
    /// The jobs start through this copy's launcher.
    case active
}

public enum LauncherEligibility {
    /// The launcher inside an app bundle.
    public static func launcher(in bundle: URL) -> URL {
        bundle.standardizedFileURL.appending(path: "Contents/MacOS/agent-launcher", directoryHint: .notDirectory)
    }

    /// The bundle is an app directly in `/Applications` or `~/Applications`.
    public static func isInApplications(_ bundle: URL, home: URL) -> Bool {
        let bundle = bundle.standardizedFileURL
        guard bundle.pathExtension == "app" else { return false }
        let parent = trimmed(bundle.deletingLastPathComponent().path)
        return parent == "/Applications" || parent == trimmed(home.appending(path: "Applications").standardizedFileURL.path)
    }

    /// Gatekeeper runs a quarantined app from a random read-only folder until it is moved.
    /// `SecTranslocateIsTranslocatedURL` is exported by Security but has no public header.
    public static func isTranslocated(_ bundle: URL) -> Bool {
        typealias Check = @convention(c) (CFURL, UnsafeMutablePointer<Bool>, UnsafeMutablePointer<Unmanaged<CFError>?>?) -> Bool
        guard let security = dlopen("/System/Library/Frameworks/Security.framework/Security", RTLD_LAZY),
              let symbol = dlsym(security, "SecTranslocateIsTranslocatedURL")
        else { return bundle.path.contains("/AppTranslocation/") }
        var translocated = false
        let answered = unsafeBitCast(symbol, to: Check.self)(bundle as CFURL, &translocated, nil)
        return answered ? translocated : bundle.path.contains("/AppTranslocation/")
    }

    /// The app may name its own launcher in the plists: the agent takes `install --launcher`, the app
    /// is directly in an Applications folder, not translocated, and its launcher passes the check.
    public static func isEligible(
        bundleURL: URL, home: URL, translocated: Bool, ownCheck: CodeCheckResult?, capabilities: Capabilities
    ) -> Bool {
        capabilities.launcher && !translocated && isInApplications(bundleURL, home: home) && ownCheck == .pass
    }

    /// `ownCheck` is nil until this copy's launcher has been checked.
    public static func evaluate(
        bundleURL: URL, home: URL, translocated: Bool, ownCheck: CodeCheckResult?, jobs: WmStatus.Jobs?,
        capabilities: Capabilities
    ) -> LauncherOffer {
        guard let jobs else { return .notOffered }
        guard capabilities.launcher else { return .agentTooOld }
        let agent = jobs.agent
        let program = agent.plist ? agent.program?.value : nil
        if program == .launcher, agent.launcher == launcher(in: bundleURL).path {
            return .active
        }
        guard !translocated, isInApplications(bundleURL, home: home) else { return .moveToApplications }
        guard ownCheck == .pass else { return .notOffered }
        switch program {
        case .launcher?: return agent.launcher.map { .useThisCopy(other: $0) } ?? .switchToLauncher
        case .wm?: return .switchToLauncher
        case nil: return .notOffered
        }
    }

    /// What a new install after pairing or connecting names: this copy's launcher when it is eligible,
    /// else what mooring chooses itself. A launcher flag clears the owner's saved choice to start mooring
    /// directly, so while `launcherOff` holds the install names none.
    public static func choice(
        bundleURL: URL, home: URL, translocated: Bool, ownCheck: CodeCheckResult?, capabilities: Capabilities,
        launcherOff: Bool = false
    ) -> LauncherChoice {
        !launcherOff && isEligible(
            bundleURL: bundleURL, home: home, translocated: translocated, ownCheck: ownCheck,
            capabilities: capabilities
        ) ? .use(launcher(in: bundleURL)) : .keep
    }

    /// What the menu offers: the Agent tab's offer, unless the owner chose to start mooring directly.
    /// That choice stays until the owner asks for the launcher in the Agent tab.
    public static func bannerOffer(_ offer: LauncherOffer, launcherOff: Bool) -> LauncherOffer {
        launcherOff ? .notOffered : offer
    }

    /// The switch went through: every job with a plist starts the way `choice` asked.
    public static func switched(_ jobs: WmStatus.Jobs?, to choice: LauncherChoice) -> Bool {
        guard let jobs else { return false }
        let present = [jobs.agent, jobs.watchdog].filter(\.plist)
        guard !present.isEmpty else { return false }
        return present.allSatisfy { job in
            switch choice {
            case .keep: true
            case .use(let launcher): job.program?.value == .launcher && job.launcher == launcher.standardizedFileURL.path
            case .noLauncher: job.program?.value == .wm
            }
        }
    }

    private static func trimmed(_ path: String) -> String {
        path.count > 1 && path.hasSuffix("/") ? String(path.dropLast()) : path
    }
}

/// The button of the Login Items row.
public enum LoginItemsButton: Equatable, Sendable {
    case updateLoginItems
    case useThisCopy

    public var title: String {
        switch self {
        case .updateLoginItems: "Update Login Items…"
        case .useThisCopy: "Use This Copy…"
        }
    }
}

/// The Agent tab's Login Items row.
public struct LoginItemsRow: Equatable, Sendable {
    public let text: String
    public let button: LoginItemsButton?

    public init(text: String, button: LoginItemsButton?) {
        self.text = text
        self.button = button
    }

    /// The line while macOS blocks the agent; its button is Open Login Items.
    public static let blocked = LoginItemsRow(text: LoginItemsText.blocked, button: nil)

    /// Only an offer to switch to this copy's launcher: Settings shows only what the owner can act on.
    public static func make(_ offer: LauncherOffer) -> LoginItemsRow? {
        switch offer {
        case .notOffered, .moveToApplications, .agentTooOld, .active: nil
        case .switchToLauncher: LoginItemsRow(text: LoginItemsText.showAsMooring, button: .updateLoginItems)
        case .useThisCopy(let other): LoginItemsRow(text: LoginItemsText.otherCopy(other), button: .useThisCopy)
        }
    }

}

/// The buttons that load the LaunchAgents wait while macOS blocks them, so the app never turns
/// the jobs back on behind the owner's Login Items switch.
public enum LoginItemsGate {
    /// The command loads the jobs with `launchctl bootstrap`: a start, an update (it reloads an enabled
    /// job that is not loaded) and every install. Stop never loads; restart refuses a job not loaded.
    public static func loads(_ command: WmCommand) -> Bool {
        switch command {
        case .install, .ctl(.start), .ctl(.update): true
        default: false
        }
    }

    /// Why such a button is off: the block, which outlasts any action, else the action on its way.
    public static func reason(blocked: Bool, lockReason: String?) -> String? {
        blocked ? LoginItemsText.turnOnFirst : lockReason
    }
}

public enum LoginItemsText {
    public static let showAsMooring = "Show the agent as Mooring in Login Items"
    public static let blocked = "macOS blocks Mooring's background items: turn Mooring on in System Settings > "
        + "General > Login Items & Extensions"
    public static let openLoginItems = "Open Login Items"
    public static let turnOnFirst = "Turn Mooring on in Login Items first."

    /// The folder of the other copy, with `~` for the home folder, so the line stays short.
    public static func otherCopy(_ path: String) -> String {
        let app = path.components(separatedBy: ".app/").first.map { $0 + ".app" } ?? path
        let folder = ((app as NSString).deletingLastPathComponent as NSString).abbreviatingWithTildeInPath
        return "The agent starts through another copy of Mooring in " + folder
    }

    /// The install ended well, but the plists do not start through this copy's launcher.
    public static let notSwitched = "The agent does not start through this copy of Mooring yet."
}
