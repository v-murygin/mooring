import Foundation

/// `wm status --json`: local facts and launchd's view of both jobs.
public struct WmStatus: Decodable, Sendable, Equatable {
    public let wmVersion: String
    /// The commands this wm added after 0.5.0 (`"tools latest"`, ...); empty for an older wm.
    public let commands: [String]
    public let paired: Bool
    public let server: String?
    public let machineId: Int?
    public let jobs: Jobs
    /// The owner chose to start the agent without Mooring's launcher; false from an older wm.
    public let launcherOff: Bool
    public let fuse: Fuse
    public let aliveAgeSeconds: Int?
    /// `status.json` as written; nil when missing, or when it is not a document this app reads.
    public let agent: AgentStatus?
    public let agentAgeSeconds: Int?
    /// `watchdog.json` as written; nil the same way.
    public let watchdog: WatchdogStatus?
    public let watchdogAgeSeconds: Int?
    public let restartNeeded: Bool
    public let power: PowerFacts?
    /// Who holds the control lock, while someone does.
    public let busy: LockHolder?

    public struct Jobs: Decodable, Sendable, Equatable {
        public let agent: JobState
        public let watchdog: JobState
    }

    private enum CodingKeys: String, CodingKey {
        case wmVersion, commands, paired, server, machineId, jobs, launcherOff, fuse, aliveAgeSeconds, agent
        case agentAgeSeconds
        case watchdog, watchdogAgeSeconds, restartNeeded, power, busy
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        wmVersion = try container.decode(String.self, forKey: .wmVersion)
        commands = try container.decodeIfPresent([String].self, forKey: .commands) ?? []
        paired = try container.decode(Bool.self, forKey: .paired)
        server = try container.decodeIfPresent(String.self, forKey: .server)
        machineId = try container.decodeIfPresent(Int.self, forKey: .machineId)
        jobs = try container.decode(Jobs.self, forKey: .jobs)
        launcherOff = try container.decodeIfPresent(Bool.self, forKey: .launcherOff) ?? false
        fuse = try container.decode(Fuse.self, forKey: .fuse)
        aliveAgeSeconds = try container.decodeIfPresent(Int.self, forKey: .aliveAgeSeconds)
        // The two state files are written by other processes, possibly a newer agent; one
        // the app cannot read must not hide the launchd facts around it.
        agent = try? container.decodeIfPresent(AgentStatus.self, forKey: .agent)
        agentAgeSeconds = try container.decodeIfPresent(Int.self, forKey: .agentAgeSeconds)
        watchdog = try? container.decodeIfPresent(WatchdogStatus.self, forKey: .watchdog)
        watchdogAgeSeconds = try container.decodeIfPresent(Int.self, forKey: .watchdogAgeSeconds)
        restartNeeded = try container.decode(Bool.self, forKey: .restartNeeded)
        power = try container.decodeIfPresent(PowerFacts.self, forKey: .power)
        busy = try container.decodeIfPresent(LockHolder.self, forKey: .busy)
    }
}

/// One LaunchAgent as launchd and the plist on disk describe it.
public struct JobState: Decodable, Sendable, Equatable {
    public let label: String
    public let plist: Bool
    /// The plist on disk is what the current wm would write; nil when there is no plist or
    /// no wm to compare with.
    public let plistCurrent: Bool?
    /// nil when launchctl did not answer in time; so are `running` and `pid`.
    public let loaded: Bool?
    public let running: Bool?
    public let pid: Int?
    /// False after the owner stopped it; nil when launchctl did not answer in time.
    public let enabled: Bool?
    /// What the plist starts; nil when there is no plist, or from an older wm.
    public let program: ContractEnum<JobProgram>?
    /// The launcher the plist names, when it starts one.
    public let launcher: String?
    /// The launcher exists and is executable; its signature is checked by `wm doctor`.
    public let launcherOK: Bool?

    private enum CodingKeys: String, CodingKey {
        case label, plist, plistCurrent, loaded, running, pid, enabled, program, launcher
        case launcherOK = "launcherOk"
    }
}

public enum JobProgram: String, Sendable {
    /// Mooring's agent launcher, which starts wm.
    case launcher
    /// wm itself.
    case wm
}

/// `agent.crashloop`: the agent stopped itself after repeated crashes.
public struct Fuse: Decodable, Sendable, Equatable {
    public let tripped: Bool
    public let since: Date?
    public let note: String?
}

public struct PowerFacts: Decodable, Sendable, Equatable {
    /// `ac` or `battery`.
    public let source: String?
    public let batteryPercent: Int?
    public let isLaptop: Bool?
    public let systemSleepMinutes: SleepMinutes?
    public let displaySleepMinutes: SleepMinutes?
    /// Other processes that keep the Mac awake.
    public let holders: [Holder]?
    /// The owner turned sleep off for the whole Mac.
    public let sleepDisabled: Bool?

    /// Minutes per power source; 0 is never.
    public struct SleepMinutes: Decodable, Sendable, Equatable {
        public let ac: Int?
        public let battery: Int?
    }

    public struct Holder: Decodable, Sendable, Equatable {
        public let pid: Int?
        public let name: String?
        public let assertion: String?
        /// The assertion's own name; nil from an agent before 0.12.
        public let named: String?
    }
}

/// The content of `control.lock` while a `wm` action holds it.
public struct LockHolder: Decodable, Sendable, Equatable {
    public let action: String?
    public let pid: Int?
    public let since: Date?
}
