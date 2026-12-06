/// Why an action on the agent waits, naming what holds it: the help of a dimmed button and the
/// line a refused click shows.
public enum BusyReason {
    public static let install = "Another install is running"
    public static let agentInstall = "An install of the agent is running"
    public static let agentUpdate = "The agent update is running"
    public static let cswapCheck = "The cswap access check is running"
    public static let pairing = "This Mac is pairing"
    public static let accountSwitch = "An account switch is running"

    /// The run or `wm ctl` the app has on its way.
    public static func of(_ command: WmCommand) -> String {
        switch command {
        case .toolsRun: install
        case .install: agentInstall
        case .ctl(.update): agentUpdate
        case .ctl(let action): of(action)
        case .prepareCswap: cswapCheck
        case .pair, .join: pairing
        case .status, .doctor, .configGet, .configSet, .tools, .toolsLatest, .accountsSwitch, .machineRename,
             .agentsCheck:
            "Another action on the agent is running"
        }
    }

    public static func of(_ action: CtlAction) -> String {
        switch action {
        case .start: "The agent is starting"
        case .stop: "The agent is stopping"
        case .restart: "The agent is restarting"
        case .update: agentUpdate
        }
    }
}
