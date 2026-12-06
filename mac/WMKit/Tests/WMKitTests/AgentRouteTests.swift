import Foundation
import Testing
import WMKit

struct AgentRouteTests {
    @Test(arguments: [
        (SettingsAction.showAgent("codex"), "codex"),
        (.checkCswap, "claude"),
        (.runTool(id: "cswap", action: "install"), "claude"),
        (.runTool(id: "hermes", action: "update"), "hermes"),
        (.runTool(id: "codex", action: "install"), "codex"),
    ])
    func eachAgentRouteOpensItsPage(action: SettingsAction, agent: String) {
        #expect(AgentRoute.page(for: action) == agent)
    }

    @Test(arguments: [SettingsAction.runTool(id: "tmux", action: "install"), .updateAgent, .repair])
    func otherRoutesOpenNoPage(action: SettingsAction) {
        #expect(AgentRoute.page(for: action) == nil)
    }

    /// A route waiting for the lock opens its page once; the owner's Back is not undone.
    @Test func aWaitingRouteOpensItsPageOnce() {
        var route = AgentRoute()
        let pending = SettingsAction.runTool(id: "cswap", action: "install")

        #expect(route.pageToOpen(for: pending) == "claude")
        #expect(route.pageToOpen(for: pending) == nil)
        #expect(route.pageToOpen(for: pending) == nil)
    }

    @Test func theSameRouteAgainOpensItsPageAgainOnceTaken() {
        var route = AgentRoute()
        let pending = SettingsAction.checkCswap

        #expect(route.pageToOpen(for: pending) == "claude")
        route.taken()
        #expect(route.pageToOpen(for: pending) == "claude")
    }

    @Test func aNewRouteOpensItsPage() {
        var route = AgentRoute()
        #expect(route.pageToOpen(for: .checkCswap) == "claude")
        #expect(route.pageToOpen(for: .runTool(id: "codex", action: "update")) == "codex")
    }

    @Test func accountsShowOnlyForAnInstalledAgent() throws {
        let found = try ToolFixtures.tool("codex") { $0["found"] = true }
        let missing = try ToolFixtures.tool("codex") { $0["found"] = false }

        #expect(AgentRoute.showsAccounts(tool: found))
        #expect(!AgentRoute.showsAccounts(tool: missing))
        #expect(!AgentRoute.showsAccounts(tool: nil))
    }
}
