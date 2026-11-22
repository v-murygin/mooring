import Foundation

/// `watchdog.json`: the watchdog's reading at the end of each pass.
public struct WatchdogStatus: Decodable, Sendable, Equatable {
    public let v: Int
    public let writtenAt: Date
    public let version: String
    public let pid: Int
    public let coreAnsweringSince: Date?
    public let agent: Probe
    public let restartsLastHour: Int
    public let gaveUp: Bool
    public let lastAction: WatchdogAction?

    /// The agent job as the watchdog saw it; a launchd fact that did not come in time is nil.
    public struct Probe: Decodable, Sendable, Equatable {
        public let loaded: Bool?
        public let running: Bool?
        public let pid: Int?
        public let enabled: Bool?
        public let crashloop: Bool
        public let aliveAgeSeconds: Int?
    }
}

public struct WatchdogAction: Decodable, Sendable, Equatable {
    public let at: Date?
    public let action: String
    public let ok: Bool
    /// `owner` for a start the owner asked for, else who acted.
    public let actor: String?
    public let detail: String?
}
