import Foundation
import Testing
@testable import WMKit

struct ToolGroupsTests {
    @Test func agentsSectionFirst() throws {
        let sections = ToolGroups.sections(try ToolFixtures.report().tools)

        #expect(sections.map(\.0) == [.agents, .accounts, .system, .helpers])
        #expect(sections[0].1.map(\.id) == ["claude", "codex", "hermes", "agy", "opencode"])
        #expect(sections[1].1.map(\.id) == ["cswap"])
        #expect(sections[2].1.map(\.id) == ["tmux", "git"])
        #expect(sections[3].1.map(\.id) == ["uv", "gh", "brew"])
    }

    @Test func eachSectionHasItsTitle() {
        #expect(ToolSection.allCases.map(\.title)
            == ["Agents", "Accounts", "Needed to run", "Helpers", "This agent"])
    }

    @Test func aSectionWithNoRowIsLeftOut() throws {
        let rows = try ToolFixtures.report().tools.filter { $0.id != "cswap" }

        #expect(ToolGroups.sections(rows).map(\.0) == [.agents, .system, .helpers])
    }

    @Test func unknownAgentGoesToAgents() throws {
        let unknown = try ToolFixtures.tool("opencode") {
            $0["id"] = "gemini"
            $0["name"] = "Gemini CLI"
        }

        let sections = ToolGroups.sections(try ToolFixtures.report().tools + [unknown])

        #expect(sections[0].0 == .agents)
        #expect(sections[0].1.last?.id == "gemini")
        #expect(sections[0].1.last?.actions == unknown.actions)
    }

    @Test func unknownGroupGoesToHelpers() throws {
        let later = try ToolFixtures.tool("uv") {
            $0["id"] = "ripgrep"
            $0["group"] = "search"
        }
        let none = try ToolFixtures.tool("uv") {
            $0["id"] = "jq"
            $0["group"] = NSNull()
        }

        let sections = ToolGroups.sections(try ToolFixtures.report().tools + [later, none])

        #expect(sections.last?.0 == .helpers)
        #expect(sections.last?.1.map(\.id) == ["uv", "gh", "brew", "ripgrep", "jq"])
    }

    @Test func gitAndHomebrewAreCompactWhenFound() throws {
        let git = try ToolFixtures.tool("git")
        let brew = try ToolFixtures.tool("brew") { $0["found"] = true; $0["path"] = "/opt/homebrew/bin/brew" }
        let claude = try ToolFixtures.tool("claude")
        let uv = try ToolFixtures.tool("uv")

        #expect(ToolRowDisplay.isCompact(git))
        #expect(ToolRowDisplay.isCompact(brew))
        #expect(!ToolRowDisplay.isCompact(claude))
        #expect(!ToolRowDisplay.isCompact(uv))
    }

    @Test func aCompactToolThatIsNotFoundIsAFullRow() throws {
        let git = try ToolFixtures.tool("git") { $0["found"] = false; $0["path"] = NSNull() }
        let brew = try ToolFixtures.tool("brew")

        #expect(!ToolRowDisplay.isCompact(git))
        #expect(!ToolRowDisplay.isCompact(brew))
    }
}
