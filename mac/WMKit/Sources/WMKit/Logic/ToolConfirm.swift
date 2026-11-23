/// The confirm dialog before a tool's command runs.
public enum ToolConfirm {
    public static func make(tool: ToolRow, action: ToolAction) -> CommandConfirm {
        let from = action.vendor.map { " from \($0)" } ?? ""
        return CommandConfirm(
            title: "\(action.label) \(tool.name)?",
            intro: "This runs the official command\(from):",
            command: action.display,
            downloads: action.downloads,
            site: action.site,
            confirm: action.label,
            alternate: "Open in Terminal"
        )
    }
}
