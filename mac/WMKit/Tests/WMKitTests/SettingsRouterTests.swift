import Foundation
import Testing
import WMKit

@MainActor
struct SettingsRouterTests {
    @Test func openSetsTheTabAndThePendingAction() {
        let router = SettingsRouter()
        #expect(router.tab == .general)

        router.open(.tools, action: .runTool(id: "cswap", action: "install"))

        #expect(router.tab == .tools)
        #expect(router.pendingAction == .runTool(id: "cswap", action: "install"))
        #expect(router.takeAction() == .runTool(id: "cswap", action: "install"))
        #expect(router.pendingAction == nil)
    }

    @Test func openWithoutAnActionDropsAnOldOne() {
        let router = SettingsRouter(tab: .agent)
        router.open(.agent, action: .updateAgent)

        router.open(.general)

        #expect(router.tab == .general)
        #expect(router.pendingAction == nil)
    }

    @Test func aUrlIsKeptUntilTaken() {
        let router = SettingsRouter()
        let url = URL(string: "wm-murygin://pair?server=https%3A%2F%2Fagents.murygin.app&code=ABCD1234")!

        router.pendingURL = url
        router.open(.connection)
        router.open(.general)

        #expect(router.pendingURL == url)
        #expect(router.takeURL() == url)
        #expect(router.takeURL() == nil)
    }

    @Test func aHeldTabKeepsItsPlaceUntilReleasedThenTheLastRouteRuns() {
        let router = SettingsRouter(tab: .connection)
        router.hold()

        router.open(.agent)
        router.open(.diagnostics, action: .repair)

        #expect(router.tab == .connection)
        #expect(router.pendingAction == nil)
        router.release()
        #expect(router.tab == .diagnostics)
        #expect(router.pendingAction == .repair)
    }

    @Test func aPairingRoutedWhileHeldWaitsForTheRelease() {
        let router = SettingsRouter(tab: .connection)
        router.hold()

        router.open(.connection, action: .pairAgain)

        #expect(router.pendingAction == nil)
        router.release()
        #expect(router.takeAction() == .pairAgain)
    }

    @Test func aLinkThatArrivesWhileHeldStaysPendingUntilTheRelease() {
        let router = SettingsRouter(tab: .connection)
        let url = URL(string: "mooring://pair?server=https%3A%2F%2Fagents.murygin.app&code=ABCD2345")!
        router.hold()

        router.pendingURL = url

        #expect(router.takeURL() == nil)
        #expect(router.pendingURL == url)
        router.release()
        #expect(router.takeURL() == url)
    }

    @Test func aHeldLinkWinsOverARouteThatFollowsIt() {
        let router = SettingsRouter(tab: .connection)
        let url = URL(string: "mooring://pair?server=https%3A%2F%2Fagents.murygin.app&code=ABCD2345")!
        router.hold()

        router.pendingURL = url
        router.open(.connection)
        router.open(.agent)
        router.release()

        #expect(router.tab == .connection)
        #expect(router.takeURL() == url)
    }

    @Test func aSecondReleaseRunsNothingAgain() {
        let router = SettingsRouter(tab: .connection)
        router.hold()
        router.open(.agent, action: .repair)
        router.release()
        #expect(router.takeAction() == .repair)
        router.open(.general)

        router.release()

        #expect(router.tab == .general)
        #expect(router.pendingAction == nil)
    }

    @Test func anAgentRouteHeldBySheetRunsOnRelease() {
        let router = SettingsRouter(tab: .connection)
        router.hold()
        router.open(.agents, action: .showAgent("codex"))
        #expect(router.tab == .connection)

        router.release()

        #expect(router.tab == .agents)
        #expect(router.takeAction() == .showAgent("codex"))
    }

    @Test func aReleaseWithNothingRoutedLeavesTheTab() {
        let router = SettingsRouter(tab: .connection)
        router.hold()
        router.release()

        #expect(router.tab == .connection)
        #expect(router.pendingAction == nil)
    }

    @Test func everyTabHasAStableRawValue() {
        #expect(SettingsTab.allCases.map(\.rawValue) == [
            "general", "agent", "agents", "connection", "power", "tools", "diagnostics",
        ])
    }
}
