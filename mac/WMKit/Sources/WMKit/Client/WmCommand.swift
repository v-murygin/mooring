import Foundation

public enum CtlAction: Equatable, Hashable, Sendable {
    case start
    case stop
    case restart
    case update(tag: String)
}

/// Which program `wm install` writes into the plists.
public enum LauncherChoice: Equatable, Hashable, Sendable {
    /// wm chooses: the launcher the plist names now, else one in an Applications folder, else wm.
    case keep
    /// This launcher, refused by wm unless it verifies.
    case use(URL)
    /// wm itself.
    case noLauncher
}

/// One `wm` subcommand the app runs, always with `--json` where wm has it.
public enum WmCommand: Equatable, Hashable, Sendable {
    case status
    case doctor
    case configGet
    /// One key per call; `json` is the value as JSON text.
    case configSet(key: String, json: String)
    case ctl(CtlAction)
    case tools
    case toolsRun(tool: String, action: String)
    case prepareCswap
    case pair(code: String, server: String)
    case install(watchdog: Bool, launcher: LauncherChoice = .keep)
    case toolsLatest
    case accountsSwitch(number: Int)
    case machineRename(name: String)
    /// `wm agents check`: whether `command` speaks ACP, with `env` set for it alone.
    case agentsCheck(command: [String], env: [String: String])
    /// JSON Lines until the panel approves or denies, or the request expires.
    case join(server: URL, name: String)

    /// The arguments after the program.
    public var argv: [String] {
        switch self {
        case .status: ["status", "--json"]
        case .doctor: ["doctor", "--json"]
        case .configGet: ["config", "get", "--json"]
        case .configSet(let key, let json): ["config", "set", key, json, "--json"]
        case .ctl(.start): ["ctl", "start", "--json"]
        case .ctl(.stop): ["ctl", "stop", "--json"]
        case .ctl(.restart): ["ctl", "restart", "--json"]
        case .ctl(.update(let tag)): ["ctl", "update", tag, "--json"]
        case .tools: ["tools", "--json"]
        case .toolsRun(let tool, let action): ["tools", "run", tool, action, "--json"]
        case .prepareCswap: ["tools", "prepare", "cswap", "--json"]
        case .pair(let code, let server): ["pair", code, "--server", server, "--json"]
        case .install(let watchdog, let launcher): ["install"] + (watchdog ? ["--watchdog"] : []) + launcher.argv
        case .toolsLatest: ["tools", "latest", "--json"]
        case .accountsSwitch(let number): ["accounts", "switch", String(number), "--json"]
        case .machineRename(let name): ["machine", "rename", name, "--json"]
        case .agentsCheck(let command, let env):
            ["agents", "check"] + env.sorted { $0.key < $1.key }.flatMap { ["--env", "\($0.key)=\($0.value)"] }
                + ["--json", "--"] + command
        case .join(let server, let name): ["join", "--server", server.absoluteString, "--name", name, "--json"]
        }
    }

    /// How long the app waits before it stops the command.
    public var timeout: Duration {
        switch self {
        case .status, .configGet, .configSet: .seconds(10)
        case .doctor, .tools, .pair, .toolsLatest, .machineRename, .agentsCheck: .seconds(30)
        case .accountsSwitch: .seconds(40)
        case .join: .seconds(660)
        case .ctl(.update): .seconds(960)
        case .ctl: .seconds(60)
        case .toolsRun: .seconds(960)
        case .prepareCswap: .seconds(150)
        case .install: .seconds(120)
        }
    }

    /// Calls with the same key share one run: a second one joins the first.
    public var joinKey: String {
        argv.joined(separator: " ")
    }

    /// The output is read line by line as it comes: JSON Lines, or text for the owner.
    public var streams: Bool {
        switch self {
        case .toolsRun, .install, .join: true
        default: false
        }
    }

    /// The answer is one JSON object on stdout; otherwise stdout is text for the owner.
    var answersJSON: Bool {
        switch self {
        case .install: false
        default: true
        }
    }

    /// Text for the owner reads stdout and stderr as one.
    var mergesStderr: Bool { !answersJSON }

    /// A name for the log, with no value the owner typed.
    var logName: String {
        switch self {
        case .status: "status"
        case .doctor: "doctor"
        case .configGet: "config get"
        case .configSet(let key, _): "config set \(key)"
        case .ctl(.start): "ctl start"
        case .ctl(.stop): "ctl stop"
        case .ctl(.restart): "ctl restart"
        case .ctl(.update): "ctl update"
        case .tools: "tools"
        case .toolsRun(let tool, let action): "tools run \(tool) \(action)"
        case .prepareCswap: "tools prepare cswap"
        case .pair: "pair"
        case .install: "install"
        case .toolsLatest: "tools latest"
        case .accountsSwitch: "accounts switch"
        case .machineRename: "machine rename"
        case .agentsCheck: "agents check"
        case .join: "join"
        }
    }
}

extension LauncherChoice {
    var argv: [String] {
        switch self {
        case .keep: []
        case .use(let launcher): ["--launcher", launcher.path]
        case .noLauncher: ["--no-launcher"]
        }
    }
}
