/// The steps that set up this Mac, in order.
public enum SetupStep: String, CaseIterable, Sendable {
    case tools
    case agentInstalled
    case paired
    case launchAgents
    case done

    public var title: String {
        switch self {
        case .tools: "Install the tools"
        case .agentInstalled: "Install the agent"
        case .paired: "Pair this Mac"
        case .launchAgents: "Install the LaunchAgents"
        case .done: "Done"
        }
    }
}

public enum SetupStatus: Equatable, Sendable {
    case done
    /// The first missing step: the one the owner does now.
    case next
    /// Missing, after the next one.
    case missing
    /// Not known until an earlier step is done.
    case unknown
}

public struct SetupStepState: Equatable, Sendable {
    public let step: SetupStep
    public let status: SetupStatus

    public init(step: SetupStep, status: SetupStatus) {
        self.step = step
        self.status = status
    }
}

/// What the setup card scans again while it waits on the owner.
public enum SetupRescan: Equatable, Sendable {
    case tools
    case status
}

public enum SetupSteps {
    public static func evaluate(
        tools: ToolsReport?, availability: WmAvailability, wm: WmStatus?
    ) -> [SetupStepState] {
        let checks: [(SetupStep, Bool?)] = [
            (.tools, tools.map { $0.tools.filter(\.required).allSatisfy(\.found) }),
            (.agentInstalled, agentInstalled(availability)),
            (.paired, wm?.paired),
            (.launchAgents, wm.map { $0.jobs.agent.plist && $0.jobs.watchdog.plist }),
        ]
        var states: [SetupStepState] = []
        var nextFound = false
        for (step, passed) in checks {
            let status: SetupStatus
            switch passed {
            case true?: status = .done
            case nil: status = .unknown
            case false?:
                status = nextFound ? .missing : .next
                nextFound = true
            }
            states.append(SetupStepState(step: step, status: status))
        }
        let allDone = states.allSatisfy { $0.status == .done }
        states.append(SetupStepState(step: .done, status: allDone ? .done : .missing))
        return states
    }

    /// The card shows only while a step is missing.
    public static func showsCard(_ states: [SetupStepState]) -> Bool {
        states.contains { $0.status == .next }
    }

    /// Installing tools, the agent or pairing happens outside the app, so the card looks again
    /// every few seconds; an action the app runs itself refreshes when it ends.
    public static func rescan(_ states: [SetupStepState]) -> SetupRescan? {
        switch states.first(where: { $0.status == .next })?.step {
        case .tools: .tools
        case .agentInstalled, .paired: .status
        case .launchAgents, .done, nil: nil
        }
    }

    private static func agentInstalled(_ availability: WmAvailability) -> Bool? {
        switch availability {
        case .unknown: nil
        case .missing: false
        case .preContract, .ready, .newerContract: true
        }
    }
}

/// How the setup card's Paired step pairs this Mac: by approving it in the panel when the agent
/// can ask to connect, else with a code from the panel.
public enum SetupPairing: Equatable, Sendable {
    case connect
    case code

    public static func of(_ capabilities: Capabilities) -> SetupPairing {
        capabilities.join ? .connect : .code
    }

    public var buttonTitle: String {
        switch self {
        case .connect: "Connect…"
        case .code: ConnectOffer.code.title
        }
    }

    public var detail: String {
        switch self {
        case .connect: "Ask to connect it, then approve it in the panel"
        case .code: "Pair it with a code from the panel's Add machine dialog"
        }
    }

    public var action: SettingsAction {
        switch self {
        case .connect: .connect
        case .code: .pairAgain
        }
    }
}
