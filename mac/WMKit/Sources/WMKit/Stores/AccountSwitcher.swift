import Foundation
import Observation

/// Switches the active Claude account through `wm accounts switch`. The menu closes on the
/// click, so the run shows as the header line and a failure stays for a while.
@MainActor
@Observable
public final class AccountSwitcher {
    /// How long a failure's line stays in the menu.
    public static let failureShownFor: TimeInterval = 300
    /// How long the header waits for `status.json` to show the new account.
    public static let settleFor: TimeInterval = 20

    /// The name of the account being switched to, while the switch runs.
    public private(set) var switching: String?
    private var failure: (line: String, at: Date)?
    /// A switch the agent took, until `status.json` shows it.
    private var settling: (number: Int, name: String, at: Date)?

    @ObservationIgnored private let status: StatusStore
    @ObservationIgnored private let now: () -> Date

    public init(status: StatusStore, now: @escaping () -> Date = Date.init) {
        self.status = status
        self.now = now
    }

    public var headerLine: String? {
        if let switching { return AccountSwitchText.header(name: switching) }
        guard let settling, now().timeIntervalSince(settling.at) < Self.settleFor,
              status.agent?.accounts?.accounts.first(where: { $0.number == settling.number })?.active != true
        else { return nil }
        return AccountSwitchText.header(name: settling.name)
    }

    /// "Switch failed: <message>", for five minutes.
    public var recentFailure: String? {
        guard let failure, now().timeIntervalSince(failure.at) < Self.failureShownFor else { return nil }
        return failure.line
    }

    /// Switches to account `number`. The active account and a switch already on its way do nothing.
    public func switchTo(number: Int, name: String) async {
        let accounts = status.agent?.accounts?.accounts ?? []
        guard switching == nil, accounts.first(where: { $0.number == number })?.active != true else { return }
        failure = nil
        settling = nil
        guard let client = status.wmClient() else {
            failure = (AccountSwitchText.failure(WmOutcome.notFound.problem ?? "tether was not found"), now())
            return
        }
        switching = name
        status.accountSwitching = true
        status.noteOwnerAction()
        let reply = await client.run(.accountsSwitch(number: number)).reply(AccountsSwitchAnswer.self)
        switching = nil
        status.accountSwitching = false
        if let message = reply.message {
            failure = (AccountSwitchText.failure(message), now())
        } else {
            settling = (number, name, now())
        }
        await status.refreshAfterAction()
    }
}
