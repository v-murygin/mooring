import Foundation
@testable import WMKit

/// The contract's tools answer, with edits.
enum ToolFixtures {
    static func report(_ edit: (inout [String: Any]) -> Void = { _ in }) throws -> ToolsReport {
        var object = try ContractFiles.object("wm-tools-v1.json")
        edit(&object)
        return try ContractDecoder.make().decode(ToolsReport.self, from: ContractFiles.json(object))
    }

    static func tool(_ id: String, _ edit: (inout [String: Any]) -> Void = { _ in }) throws -> ToolRow {
        var object = try ContractFiles.object("wm-tools-v1.json")
        var rows = object["tools"] as! [[String: Any]]
        let index = rows.firstIndex { $0["id"] as? String == id }!
        edit(&rows[index])
        object["tools"] = rows
        let data = try ContractFiles.json(object)
        return try ContractDecoder.make().decode(ToolsReport.self, from: data).tools[index]
    }

    static func action(_ tool: ToolRow, _ id: String) -> ToolAction {
        tool.actions.first { $0.id == id }!
    }

    static func doctor(hooks edit: (inout [String: Any]) -> Void = { _ in }) throws -> DoctorReport {
        var object = try ContractFiles.object("wm-doctor-v1.json")
        var checks = object["checks"] as! [[String: Any]]
        let index = checks.firstIndex { $0["id"] as? String == "hooks" }!
        edit(&checks[index])
        object["checks"] = checks
        return try ContractDecoder.make().decode(DoctorReport.self, from: ContractFiles.json(object))
    }

    static func wm() throws -> WmStatus {
        try ContractDecoder.make().decode(WmStatus.self, from: ContractFiles.data("wm-status-v1.json"))
    }
}
