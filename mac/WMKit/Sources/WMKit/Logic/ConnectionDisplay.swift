import Foundation

/// One line of state with how it reads: fine, worth a look, broken, or not known.
public struct StatusLine: Equatable, Sendable {
    public enum Tone: Equatable, Sendable {
        case ok
        case warning
        case problem
        case unknown
    }

    public let tone: Tone
    public let text: String

    public init(tone: Tone, text: String) {
        self.tone = tone
        self.text = text
    }
}

/// What Settings > Connection shows: the pairing, the heartbeat to the server and the panel link.
public struct ConnectionDisplay: Equatable, Sendable {
    public let server: String?
    public let machineName: String?
    public let machineId: Int?
    /// nil while wm has not said.
    public let paired: Bool?
    public let heartbeat: StatusLine
    public let panelLink: StatusLine
    /// The server refused this Mac's token: only a new pairing helps.
    public let refused: Bool

    public static func evaluate(
        wm: WmStatus?,
        agent: AgentStatus?,
        agentFile: AgentFileState,
        availability: WmAvailability = .ready,
        now: Date,
        timeZone: TimeZone = .current
    ) -> ConnectionDisplay {
        let paired = wm?.paired
        let reading = paired == false ? nil : agent
        let unknown = unknownLine(paired: paired, agent: agent, file: agentFile, availability: availability)
        return ConnectionDisplay(
            server: paired == false ? nil : (wm?.server ?? reading?.server),
            machineName: reading?.machineName,
            machineId: paired == false ? nil : (wm?.machineId ?? reading?.machineId),
            paired: paired,
            heartbeat: unknown ?? reading.map { heartbeat($0.core, now: now, timeZone: timeZone) }
                ?? StatusLine(tone: .unknown, text: "Not known"),
            panelLink: unknown ?? reading.map { panelLink($0.panel, now: now, timeZone: timeZone) }
                ?? StatusLine(tone: .unknown, text: "Not known"),
            refused: unknown == nil && reading?.core.isRefused == true
        )
    }

    /// The heartbeat and the panel link as one line: "Online" while both are fine, else the line that
    /// is wrong, the heartbeat first, since without it the panel shows this Mac offline.
    public var summary: StatusLine {
        if heartbeat.tone == .ok, panelLink.tone == .ok {
            return StatusLine(tone: .ok, text: "Online")
        }
        if heartbeat.tone != .ok {
            return StatusLine(tone: heartbeat.tone, text: heartbeat.tone == .unknown ? heartbeat.text : "Server: " + heartbeat.text)
        }
        return StatusLine(tone: panelLink.tone, text: "Panel link: " + panelLink.text)
    }

    /// `<server>/machines?machine=<id>`.
    public var machineURL: URL? {
        guard let machineId, let base = panelURL else { return nil }
        return base.appending(path: "machines")
            .appending(queryItems: [URLQueryItem(name: "machine", value: String(machineId))])
    }

    /// `<server>/`, only for a web address.
    public var panelURL: URL? {
        guard let server, let url = URL(string: server), ["https", "http"].contains(url.scheme ?? "") else {
            return nil
        }
        return url.appending(path: "")
    }

    private static func unknownLine(
        paired: Bool?, agent: AgentStatus?, file: AgentFileState, availability: WmAvailability
    ) -> StatusLine? {
        if paired == false {
            return StatusLine(tone: .unknown, text: "Not paired")
        }
        // An agent from before the JSON commands writes no state file, running or not.
        if availability == .preContract {
            return StatusLine(tone: .unknown, text: "Not known - this agent does not report it")
        }
        switch file {
        case .fresh where agent != nil: return nil
        case .stale(let seconds):
            return StatusLine(
                tone: .unknown, text: "Not known - the agent's last reading is \(seconds) s old"
            )
        case .stopped: return StatusLine(tone: .unknown, text: "Not known - the agent is not running")
        default: return StatusLine(tone: .unknown, text: "Not known - no reading from the agent")
        }
    }

    private static func heartbeat(_ core: CoreLink, now: Date, timeZone: TimeZone) -> StatusLine {
        if let since = core.failingSince {
            let why = [core.reason, core.detail].compactMap { $0 }.filter { !$0.isEmpty }
                .joined(separator: ", ")
            let head = "Failing " + Ages.since(since, now: now, timeZone: timeZone)
            return StatusLine(tone: .problem, text: why.isEmpty ? head : "\(head): \(why)")
        }
        guard let last = core.lastOkAt else { return StatusLine(tone: .unknown, text: "No heartbeat yet") }
        return StatusLine(tone: .ok, text: "Last heartbeat " + Ages.ago(last, now: now))
    }

    private static func panelLink(_ panel: PanelLink, now: Date, timeZone: TimeZone) -> StatusLine {
        let since = panel.since.map { " " + Ages.since($0, now: now, timeZone: timeZone) } ?? ""
        if panel.open {
            return StatusLine(tone: .ok, text: "Open" + since)
        }
        let error = panel.lastError.map { " (\($0))" } ?? ""
        return StatusLine(tone: .warning, text: "Reconnecting" + since + error)
    }
}

extension StatusStore {
    public var connectionDisplay: ConnectionDisplay {
        ConnectionDisplay.evaluate(
            wm: wm, agent: agent, agentFile: agentFile, availability: availability, now: now()
        )
    }
}
