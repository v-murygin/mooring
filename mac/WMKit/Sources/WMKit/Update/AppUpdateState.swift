import Foundation

/// Why an update stopped, and what Try Again does.
public struct UpdateFailure: Equatable, Sendable {
    public let message: String
    /// The release Try Again downloads again; nil: Try Again checks again.
    public let release: AppRelease?
    /// The app cannot replace itself: the Terminal lines that update by hand follow the message.
    public let byHand: Bool

    public init(message: String, release: AppRelease?, byHand: Bool = false) {
        self.message = message
        self.release = release
        self.byHand = byHand
    }
}

/// Where the app's own update stands, as the versions line in Settings > General shows it.
public enum AppUpdateState: Equatable, Sendable {
    case idle
    case checking
    case upToDate(checkedAt: Date)
    case available(AppRelease)
    /// `bytes` is the size of the DMG on disk so far.
    case downloading(AppRelease, bytes: Int)
    case verifying(AppRelease)
    /// Verified and staged beside the app; Relaunch or the next quit puts it in place.
    case ready(AppRelease)
    /// In place; the app quits and opens again.
    case installing(AppRelease)
    case failed(UpdateFailure)
    /// gh is missing (Tools installs it) or signed out (`gh auth login` in Terminal, then Try Again).
    case needsGh(String)

    /// Something runs that a check or a download would get in the way of.
    public var isWorking: Bool {
        switch self {
        case .checking, .downloading, .verifying, .installing: true
        case .idle, .upToDate, .available, .ready, .failed, .needsGh: false
        }
    }

    /// `now` decides whether a check time needs its day.
    public func line(app: SemVer, now: Date = Date()) -> String {
        switch self {
        case .idle: "Mooring \(app)"
        case .checking: "Checking for updates"
        case .upToDate(let at): "Mooring is up to date (checked \(Ages.moment(at, now: now)))"
        case .available(let release): "Mooring \(release.version) is available"
        case .downloading(let release, let bytes):
            "Downloading \(release.version) - \(Self.megabytes(bytes, of: release.size))"
        case .verifying: "Checking the download"
        case .ready(let release): AppUpdateText.readyTitle(release.version)
        case .installing(let release): "Mooring \(release.version) is installed and opens again"
        case .failed(let failure): failure.message
        case .needsGh(let text): text
        }
    }

    public var button: AppUpdateButton? {
        switch self {
        case .idle, .upToDate: .check
        case .available(let release): .update(release.version)
        case .downloading: .stop
        case .ready: .relaunch
        case .failed: .tryAgain
        case .needsGh(let text): text == UpdateFailureText.ghMissing ? .openTools : .tryAgain
        case .checking, .verifying, .installing: nil
        }
    }

    /// The download bar's value, bytes on disk over the asset size.
    public var fraction: Double? {
        guard case .downloading(let release, let bytes) = self, release.size > 0 else { return nil }
        return min(1, Double(bytes) / Double(release.size))
    }

    /// The release on offer, for the menu's banner.
    public var available: SemVer? {
        if case .available(let release) = self { release.version } else { nil }
    }

    /// The one-time line of the first launch after an update.
    public static func updatedLine(_ version: SemVer) -> String {
        "Updated to \(version)"
    }

    /// "12 of 18 MB"; a download under 10 MB shows tenths.
    static func megabytes(_ bytes: Int, of total: Int) -> String {
        let format = total < 10_000_000 ? "%.1f" : "%.0f"
        let part = String(format: format, Double(bytes) / 1_000_000)
        let whole = String(format: format, Double(total) / 1_000_000)
        return "\(part) of \(whole) MB"
    }
}

public enum AppUpdateButton: Equatable, Sendable {
    case check
    case update(SemVer)
    case stop
    case relaunch
    case tryAgain
    case openTools

    public var title: String {
        switch self {
        case .check: "Check for Updates"
        case .update(let version): "Update to \(version)"
        case .stop: "Stop"
        case .relaunch: "Relaunch"
        case .tryAgain: "Try Again"
        case .openTools: "Open Tools"
        }
    }
}

/// The alert once a download is verified and staged.
public enum AppUpdateText {
    public static func readyTitle(_ version: SemVer) -> String {
        "Mooring \(version) is ready"
    }

    public static let readyMessage = "Mooring quits and opens again. The agent keeps running."
    public static let relaunch = "Relaunch"
    public static let later = "Later"
}
