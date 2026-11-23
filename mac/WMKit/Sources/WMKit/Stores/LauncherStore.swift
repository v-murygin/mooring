import Foundation
import Observation

/// This copy of the app and the agent's Login Items: whether the owner switched Tether off there,
/// whether this copy's launcher verifies, and what the app offers from it.
@MainActor
@Observable
public final class LauncherStore {
    /// macOS holds the agent's LaunchAgent for the owner's approval in Login Items.
    public private(set) var blocked = false
    /// The signature check of this copy's launcher; nil until it has answered.
    public private(set) var ownCheck: CodeCheckResult?
    public let ownLauncher: URL

    @ObservationIgnored private let status: StatusStore
    @ObservationIgnored private let reader: any LoginItemsStatusReading
    @ObservationIgnored private let checker: any CodeChecking
    @ObservationIgnored private let bundleURL: URL
    @ObservationIgnored private let home: URL
    @ObservationIgnored private let translocated: Bool
    @ObservationIgnored private let readsLauncherOff: @MainActor (WmStatus?) -> Bool

    /// Reads the switch now and again after every `wm status`. `launcherOff` reads the owner's saved
    /// choice to start tether directly from a status.
    public init(
        status: StatusStore, reader: any LoginItemsStatusReading, checker: any CodeChecking, bundleURL: URL,
        home: URL, translocated: Bool,
        launcherOff: @escaping @MainActor (WmStatus?) -> Bool = LauncherStore.launcherOff
    ) {
        readsLauncherOff = launcherOff
        self.status = status
        self.reader = reader
        self.checker = checker
        self.bundleURL = bundleURL
        self.home = home
        self.translocated = translocated
        ownLauncher = LauncherEligibility.launcher(in: bundleURL)
        refresh()
        status.onRefresh { [weak self] in self?.refresh() }
    }

    public func refresh() {
        let plist = LoginItemsStatus.agentPlist(home: home, label: status.wm?.jobs.agent.label)
        let value = reader.agentBlocked(plist: plist)
        if value != blocked { blocked = value }
    }

    /// Checks this copy's launcher once, off the main actor: the check reads the whole file.
    public func checkOwnLauncher() async {
        guard ownCheck == nil else { return }
        let checker = checker
        let launcher = ownLauncher
        ownCheck = await Task.detached {
            checker.check(launcher, requirement: CodeRequirement.developerID(identifier: CodeRequirement.launcherIdentifier))
        }.value
    }

    /// The owner's saved choice to start tether directly; an agent that does not report one has none.
    public static func launcherOff(_ wm: WmStatus?) -> Bool {
        false
    }

    /// The owner chose Start Without Tether, and Repair keeps that choice.
    public var launcherOff: Bool { readsLauncherOff(status.wm) }

    /// The menu's offer: none while the owner's choice to start tether directly stands.
    public var bannerOffer: LauncherOffer {
        LauncherEligibility.bannerOffer(offer, launcherOff: launcherOff)
    }

    public var offer: LauncherOffer {
        LauncherEligibility.evaluate(
            bundleURL: bundleURL, home: home, translocated: translocated, ownCheck: ownCheck,
            jobs: status.wm?.jobs, capabilities: Capabilities.from(status.wm)
        )
    }

    /// The launcher a new install after pairing or connecting names.
    public var choice: LauncherChoice {
        LauncherEligibility.choice(
            bundleURL: bundleURL, home: home, translocated: translocated, ownCheck: ownCheck,
            capabilities: Capabilities.from(status.wm)
        )
    }

    /// Why a button that loads the LaunchAgents is off.
    public func bootstrapReason(lockReason: String?) -> String? {
        LoginItemsGate.reason(blocked: blocked, lockReason: lockReason)
    }
}
