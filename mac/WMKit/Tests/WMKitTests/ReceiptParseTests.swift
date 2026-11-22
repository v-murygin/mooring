import Foundation
import Testing
import WMKit

struct ReceiptParseTests {
    /// The receipt the agent's own tests read, so both sides parse the same text.
    private func agentFixtureReceipt() throws -> String {
        let url = ContractFiles.repoFolder.appending(path: "agent/tests/fixtures/uv-receipt.toml")
        return try String(contentsOf: url, encoding: .utf8)
    }

    @Test func theUvReceiptsGitValueBecomesTheInstallSource() throws {
        let receipt = try agentFixtureReceipt()
        #expect(ReceiptParser.installSource(receipt: receipt) == "git+file:///scratch/repo@{tag}#subdirectory=pkg")

        let pinned = """
            [tool]
            requirements = [{ name = "workflow-murygin", git = "ssh://git@github.com/owner/repo?subdirectory=agent&rev=v0.4.1#0123abc" }]
            """
        #expect(
            ReceiptParser.installSource(receipt: pinned)
                == "git+ssh://git@github.com/owner/repo@{tag}#subdirectory=agent"
        )

        let noSubdirectory = #"requirements = [{ name = "workflow-murygin", git = "https://example.com/repo?rev=v0.4.1" }]"#
        #expect(ReceiptParser.installSource(receipt: noSubdirectory) == "git+https://example.com/repo@{tag}")
    }

    @Test func anotherGitRequirementListedFirstIsSkipped() {
        let withExtras = """
            [tool]
            requirements = [
                { name = "helper", git = "https://example.com/helper?rev=v1.0.0" },
                { name = "workflow-murygin", git = "https://example.com/repo?subdirectory=agent&rev=v0.4.1" },
            ]
            """
        #expect(
            ReceiptParser.installSource(receipt: withExtras) == "git+https://example.com/repo@{tag}#subdirectory=agent"
        )
    }

    @Test func aReceiptWithoutGitIsNil() {
        let fromIndex = """
            [tool]
            requirements = [{ name = "workflow-murygin" }]
            entrypoints = [{ name = "wm", install-path = "/Users/owner/.local/bin/wm", from = "workflow-murygin" }]
            """
        #expect(ReceiptParser.installSource(receipt: fromIndex) == nil)
        #expect(ReceiptParser.installSource(receipt: "") == nil)
    }
}
