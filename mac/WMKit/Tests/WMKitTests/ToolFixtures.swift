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
}
