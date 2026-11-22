import Foundation
import Testing
@testable import WMKit

struct CswapAccessTextTests {
    private let now = utc("2026-11-22T05:01:20Z")

    @Test func aReadNamesWhatThisAppAndTheAgentSaw() {
        let lines = CswapAccessText.lines(
            .reads(accounts: 2, agentReadAt: utc("2026-11-22T05:00:40Z")), now: now
        )

        #expect(lines == ["This app: read 2 accounts", "The agent: last read 40 s ago"])
    }

    @Test func oneAccountIsSingularAndAnUnreadAgentSaysSo() {
        let lines = CswapAccessText.lines(.reads(accounts: 1, agentReadAt: nil), now: now)

        #expect(lines == ["This app: read 1 account", "The agent: has not read the accounts yet"])
    }

    @Test func aCswapErrorComesWithTheAlwaysAllowHint() {
        let lines = CswapAccessText.lines(.failed(code: "cswap_failed", message: "Keychain is locked"), now: now)

        #expect(lines == [
            "Keychain is locked",
            "If macOS asked for Keychain access, choose Always Allow and run the check again.",
        ])
    }

    @Test func notConsoleIsJustItsMessage() {
        let lines = CswapAccessText.lines(
            .failed(code: "not_console", message: "Open this from the Mac's own screen"), now: now
        )

        #expect(lines == ["Open this from the Mac's own screen"])
    }
}
