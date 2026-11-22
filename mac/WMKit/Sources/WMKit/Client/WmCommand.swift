public enum CtlAction: Equatable, Hashable, Sendable {
    case start
    case stop
    case restart
    case update(tag: String)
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
    case install(watchdog: Bool)
    /// A `/bin/zsh -c` script with the same environment; with `toolDir`, the only commands that
    /// are not wm.
    case shell(script: String)
    /// `uv tool dir` through the same shell: where uv keeps its tools. It answers at once, so it
    /// gets a short wall of its own.
    case toolDir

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
        case .install(let watchdog): watchdog ? ["install", "--watchdog"] : ["install"]
        case .shell(let script): ["-c", script]
        case .toolDir: ["-c", "uv tool dir"]
        }
    }

    /// How long the app waits before it stops the command.
    public var timeout: Duration {
        switch self {
        case .status, .configGet, .configSet: .seconds(10)
        case .doctor, .tools, .pair, .toolDir: .seconds(30)
        case .ctl(.update): .seconds(960)
        case .ctl: .seconds(60)
        case .toolsRun, .shell: .seconds(960)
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
        case .toolsRun, .install, .shell: true
        default: false
        }
    }

    /// The answer is one JSON object on stdout; otherwise stdout is text for the owner.
    var answersJSON: Bool {
        switch self {
        case .install, .shell, .toolDir: false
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
        case .shell: "shell"
        case .toolDir: "uv tool dir"
        }
    }
}
