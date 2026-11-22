import Testing
import WMKit

struct CommandConfirmTests {
    @Test func titleAndExactCommandText() {
        let install = CommandConfirm.installLaunchAgents(cli: "tether")
        #expect(install.title == "Install the LaunchAgents?")
        #expect(install.command == "tether install --watchdog")
        #expect(install.confirm == "Install")
        #expect(install.footer == "Runs as you, without administrator rights. The output stays on this Mac.")
        #expect(install.downloadsLine == nil)
        #expect(install.siteLine == nil)
        #expect(install.cancelIsDefault)

        let script = "curl -fsSL https://claude.ai/install.sh | bash\n  # second line kept as is "
        let tool = CommandConfirm(
            title: "Install Claude Code?",
            intro: "This runs the official command from Anthropic:",
            command: script,
            downloads: "https://claude.ai/install.sh",
            site: "https://claude.com/claude-code",
            confirm: "Install"
        )
        #expect(tool.command == script)
        #expect(tool.downloadsLine == "Downloads from: https://claude.ai/install.sh")
        #expect(tool.siteLine == "Vendor site: https://claude.com/claude-code")
    }

    @Test func theAgentUpdateTakesReturnAndAnInstallLeavesItToCancel() {
        let plan = BootstrapPlan(command: "uv tool install --force 'x' && wm install --watchdog", downloads: "https://github.com/owner/repo")

        let update = plan.confirm(SemVer(0, 5, 0))

        #expect(update.title == "Update the agent to v0.5.0?")
        #expect(update.confirm == "Update")
        #expect(!update.cancelIsDefault)
        #expect(update.downloadsLine == "Downloads from: https://github.com/owner/repo")
        #expect(CommandConfirm.installLaunchAgents(cli: "tether").cancelIsDefault)
    }

    @Test func theInstallCommandNamesTheCliFound() {
        #expect(CommandConfirm.installLaunchAgents(cli: "wm").command == "wm install --watchdog")
        #expect(CommandConfirm.installLaunchAgents(cli: "tether").command == "tether install --watchdog")
    }
}
