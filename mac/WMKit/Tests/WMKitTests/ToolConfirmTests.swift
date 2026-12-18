import Foundation
import Testing
@testable import WMKit

struct ToolConfirmTests {
    @Test func installClaudeCodeShowsTheCommandTheDownloadAndTheVendorSite() throws {
        let tool = try ToolFixtures.tool("claude") {
            $0["found"] = false
            $0["actions"] = [[
                "id": "install", "label": "Install", "kind": "run", "runnable": true,
                "display": "curl -fsSL https://claude.ai/install.sh | bash",
                "downloads": "https://claude.ai/install.sh", "vendor": "Anthropic",
                "site": "https://code.claude.com/docs/en/setup", "unavailable": NSNull(),
            ]]
        }

        let confirm = ToolConfirm.make(tool: tool, action: ToolFixtures.action(tool, "install"))

        #expect(confirm.title == "Install Claude Code?")
        #expect(confirm.intro == "This runs the official command from Anthropic:")
        #expect(confirm.command == "curl -fsSL https://claude.ai/install.sh | bash")
        #expect(confirm.downloadsLine == "Downloads from: https://claude.ai/install.sh")
        #expect(confirm.siteLine == "Vendor site: https://code.claude.com/docs/en/setup")
        #expect(confirm.footer == "Runs as you, without administrator rights. The output stays on this Mac.")
        #expect(confirm.confirm == "Install")
    }

    @Test func updateTmuxTitleAndButton() throws {
        let tool = try ToolFixtures.tool("tmux") {
            $0["actions"] = [[
                "id": "update", "label": "Update", "kind": "run", "runnable": true,
                "display": "brew upgrade tmux", "downloads": NSNull(), "vendor": "Homebrew",
                "site": "https://github.com/tmux/tmux", "unavailable": NSNull(),
            ]]
        }

        let confirm = ToolConfirm.make(tool: tool, action: ToolFixtures.action(tool, "update"))

        #expect(confirm.title == "Update tmux?")
        #expect(confirm.confirm == "Update")
        #expect(confirm.command == "brew upgrade tmux")
        #expect(confirm.downloadsLine == nil)
    }

    @Test func aCommandWithoutAVendorStillReadsAsACommand() throws {
        let tool = try ToolFixtures.tool("uv")
        let action = ToolFixtures.action(tool, "update")
        let bare = ToolAction(
            id: action.id, label: action.label, kind: action.kind, runnable: true,
            display: action.display, downloads: nil, vendor: nil, site: nil, unavailable: nil
        )

        let confirm = ToolConfirm.make(tool: tool, action: bare)

        #expect(confirm.intro == "This runs the official command:")
        #expect(confirm.siteLine == nil)
    }

    @Test func openInTerminalIsAThirdButtonAndCancelIsTheDefault() throws {
        let tool = try ToolFixtures.tool("uv")

        let confirm = ToolConfirm.make(tool: tool, action: ToolFixtures.action(tool, "update"))

        #expect(confirm.confirm == "Update")
        #expect(confirm.alternate == "Open in Terminal")
        #expect(confirm.defaultsToCancel)
    }

    @Test func otherConfirmsHaveNoThirdButton() {
        #expect(CommandConfirm.installLaunchAgents(cli: "mooring").alternate == nil)
    }
}
