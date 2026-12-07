import Foundation
import Testing
@testable import WMKit

struct SetupStepsTests {
    private func status(_ edit: (inout [String: Any]) -> Void = { _ in }) throws -> WmStatus {
        var object = try ContractFiles.object("wm-status-v1.json")
        edit(&object)
        return try ContractDecoder.make().decode(WmStatus.self, from: ContractFiles.json(object))
    }

    private func tools(missing: Set<String> = []) throws -> ToolsReport {
        var object = try ContractFiles.object("wm-tools-v1.json")
        var rows = object["tools"] as! [[String: Any]]
        for index in rows.indices where missing.contains(rows[index]["id"] as! String) {
            rows[index]["found"] = false
        }
        object["tools"] = rows
        return try ContractDecoder.make().decode(ToolsReport.self, from: ContractFiles.json(object))
    }

    private func statuses(_ states: [SetupStepState]) -> [SetupStatus] {
        states.map(\.status)
    }

    @Test func stepsInOrderFirstMissingFirst() throws {
        let notPaired = try status {
            $0["paired"] = false
            var jobs = $0["jobs"] as! [String: [String: Any]]
            jobs["agent"]?["plist"] = false
            jobs["watchdog"]?["plist"] = false
            $0["jobs"] = jobs
        }

        let states = SetupSteps.evaluate(
            tools: try tools(missing: ["tmux"]), availability: .ready, wm: notPaired
        )

        #expect(states.map(\.step) == [.tools, .agentInstalled, .paired, .launchAgents, .done])
        #expect(statuses(states) == [.next, .done, .missing, .missing, .missing])
        #expect(SetupSteps.showsCard(states))
    }

    @Test func withoutWmOnlyTheAgentStepIsKnown() {
        let states = SetupSteps.evaluate(tools: nil, availability: .missing, wm: nil)

        #expect(statuses(states) == [.unknown, .next, .unknown, .unknown, .missing])
        #expect(SetupSteps.showsCard(states))
    }

    @Test func aMissingOptionalToolIsNotASetupStep() throws {
        let states = SetupSteps.evaluate(
            tools: try tools(missing: ["gh", "cswap"]), availability: .ready, wm: try status()
        )

        #expect(states.first?.status == .done)
    }

    @Test func doneWhenAllPass() throws {
        let states = SetupSteps.evaluate(tools: try tools(), availability: .ready, wm: try status())

        #expect(statuses(states) == [.done, .done, .done, .done, .done])
        #expect(!SetupSteps.showsCard(states))
        #expect(SetupSteps.rescan(states) == nil)
    }

    @Test func anAgentBeforeTheJsonCommandsShowsNoCard() {
        let states = SetupSteps.evaluate(tools: nil, availability: .preContract, wm: nil)

        #expect(!SetupSteps.showsCard(states))
    }

    @Test func rescanOnlyWhileAStepWaitsOnTheOwner() throws {
        let ready = try status()
        let noPlists = try status {
            var jobs = $0["jobs"] as! [String: [String: Any]]
            jobs["watchdog"]?["plist"] = false
            $0["jobs"] = jobs
        }
        let notPaired = try status { $0["paired"] = false }

        let toolsMissing = SetupSteps.evaluate(
            tools: try tools(missing: ["tmux"]), availability: .ready, wm: ready
        )
        let agentMissing = SetupSteps.evaluate(tools: nil, availability: .missing, wm: nil)
        let unpaired = SetupSteps.evaluate(tools: try tools(), availability: .ready, wm: notPaired)
        let launchAgentsMissing = SetupSteps.evaluate(tools: try tools(), availability: .ready, wm: noPlists)

        #expect(SetupSteps.rescan(toolsMissing) == .tools)
        #expect(SetupSteps.rescan(agentMissing) == .status)
        #expect(SetupSteps.rescan(unpaired) == .status)
        #expect(SetupSteps.showsCard(launchAgentsMissing))
        #expect(SetupSteps.rescan(launchAgentsMissing) == nil)
    }
}
