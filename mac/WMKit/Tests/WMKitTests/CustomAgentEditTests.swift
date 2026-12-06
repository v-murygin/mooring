import Foundation
import Testing
import WMKit

struct CustomAgentEditTests {
    private let goose = CustomAgent(name: "goose", label: "Goose", command: "/opt/homebrew/bin/goose",
                                    args: ["acp"], env: ["GOOSE_PROVIDER": "anthropic"])

    @Test func claudeAndAMissingAgentHaveNoSwitch() {
        #expect(!CustomAgentEdit.hasSwitch(agent: "claude", found: true))
        #expect(!CustomAgentEdit.hasSwitch(agent: "hermes", found: false))
        #expect(CustomAgentEdit.hasSwitch(agent: "hermes", found: true))
    }

    @Test func aSwitchAddsOrDropsTheAgent() {
        #expect(CustomAgentEdit.switched(["hermes"], agent: "agy", on: false) == ["hermes", "agy"])
        #expect(CustomAgentEdit.switched(["hermes", "agy"], agent: "hermes", on: true) == ["agy"])
        #expect(CustomAgentEdit.switched(["hermes"], agent: "hermes", on: false) == ["hermes"])
    }

    @Test func argumentsSplitLikeAShellLine() {
        #expect(CustomAgentEdit.split("acp") == ["acp"])
        #expect(CustomAgentEdit.split("  --model 'big one'  \"a b\" c\\ d '' ") == ["--model", "big one", "a b", "c d", ""])
        #expect(CustomAgentEdit.split("") == [])
        #expect(CustomAgentEdit.split("'open") == nil)
        #expect(CustomAgentEdit.split("end\\") == nil)
        for args in [["acp"], ["a b", "it's", "", "--x=1"]] {
            #expect(CustomAgentEdit.split(CustomAgentEdit.join(args)) == args)
        }
    }

    @Test func aDraftIsCheckedAsTheAgentChecksIt() {
        var draft = CustomAgentEdit.Draft(name: "goose", command: "goose", arguments: "acp")
        #expect(CustomAgentEdit.problems(draft, taken: []).isEmpty)
        for name in ["Goose", "", "1x", String(repeating: "a", count: 33)] {
            draft.name = name
            #expect(CustomAgentEdit.problems(draft, taken: []).count == 1, "\(name)")
        }
        draft.name = "codex"
        #expect(CustomAgentEdit.problems(draft, taken: []) == ["The name codex is taken."])
        draft.name = "goose"
        #expect(CustomAgentEdit.problems(draft, taken: ["goose"]) == ["The name goose is taken."])
        draft.command = "  "
        draft.arguments = "'x"
        draft.label = String(repeating: "l", count: 41)
        draft.env = [.init(name: "1BAD", value: "x")]
        #expect(CustomAgentEdit.problems(draft, taken: []).count == 4)
        draft.env = [.init(name: "A", value: "1"), .init(name: "A", value: "2")]
        #expect(CustomAgentEdit.problems(draft, taken: []).contains("An environment name is listed twice."))
    }

    @Test func aDraftSavesAsConfigKeepsIt() throws {
        let draft = CustomAgentEdit.Draft(
            name: "goose", label: "  Goose   AI ", command: " goose ", arguments: "acp --verbose",
            env: [.init(name: "KEY", value: "v"), .init(name: "", value: "ignored")]
        )
        let agent = try #require(CustomAgentEdit.agent(draft, taken: []))
        #expect(agent == CustomAgent(name: "goose", label: "Goose AI", command: "goose",
                                     args: ["acp", "--verbose"], env: ["KEY": "v"]))
        let same = CustomAgentEdit.Draft(name: "goose", label: "goose", command: "goose")
        #expect(CustomAgentEdit.agent(same, taken: [])?.label == nil)
        #expect(CustomAgentEdit.Draft(goose).arguments == "acp")
        #expect(CustomAgentEdit.agent(CustomAgentEdit.Draft(goose), taken: []) == goose)
    }

    @Test func savingReplacesByNameAndRemovingDrops() {
        let other = CustomAgent(name: "amp", label: nil, command: "amp", args: [], env: [:])
        let edited = CustomAgent(name: "goose", label: nil, command: "goose", args: [], env: [:])
        #expect(CustomAgentEdit.saving(other, in: [goose]) == [goose, other])
        #expect(CustomAgentEdit.saving(edited, in: [goose, other]) == [edited, other])
        #expect(CustomAgentEdit.removing("goose", from: [goose, other]) == [other])
        #expect(CustomAgentEdit.commandLine(goose) == "/opt/homebrew/bin/goose acp")
        #expect(CustomAgentEdit.commandLine(other) == "amp")
    }

    @Test func anAgentEncodesWithoutEmptyFields() throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        let plain = CustomAgent(name: "amp", label: "amp", command: "amp", args: [], env: [:])
        #expect(String(decoding: try encoder.encode(plain), as: UTF8.self) == #"{"command":"amp","name":"amp"}"#)
        #expect(String(decoding: try encoder.encode(goose), as: UTF8.self)
            == #"{"args":["acp"],"command":"/opt/homebrew/bin/goose","env":{"GOOSE_PROVIDER":"anthropic"},"label":"Goose","name":"goose"}"#)
    }
}
