import Foundation

/// The system tools an app update spawns, each by absolute path; gh is found apart.
public struct UpdateTools: Sendable, Equatable {
    public let spctl: URL
    public let hdiutil: URL
    public let ditto: URL

    public init(spctl: URL, hdiutil: URL, ditto: URL) {
        self.spctl = spctl
        self.hdiutil = hdiutil
        self.ditto = ditto
    }

    public static let system = UpdateTools(
        spctl: URL(fileURLWithPath: "/usr/sbin/spctl"),
        hdiutil: URL(fileURLWithPath: "/usr/bin/hdiutil"),
        ditto: URL(fileURLWithPath: "/usr/bin/ditto")
    )

    /// A fixture's fakes, in its scenario's `bin/`.
    public static func scenario(_ folder: URL) -> UpdateTools {
        let bin = folder.appending(path: "bin", directoryHint: .isDirectory)
        return UpdateTools(
            spctl: bin.appending(path: "spctl"), hdiutil: bin.appending(path: "hdiutil"),
            ditto: bin.appending(path: "ditto")
        )
    }

    /// Built from nothing, so no token in the app's own environment can reach gh: gh reads its
    /// own credential store under `HOME`, never prompts and never checks for its own updates.
    public static func environment(home: URL) -> [String: String] {
        [
            "HOME": home.standardizedFileURL.path,
            "PATH": WmLocator.launchdPath(home: home),
            "LANG": "en_US.UTF-8",
            "GH_PROMPT_DISABLED": "1",
            "GH_NO_UPDATE_NOTIFIER": "1",
            "NO_COLOR": "1",
        ]
    }

    /// spctl writes only to stderr. A pass is exit 0, a `<path>: accepted` line and a notarized
    /// Developer ID source; the origin names the developer, so it is not pinned.
    public static func spctlAccepts(_ result: ToolResult) -> Bool {
        let lines = result.stderr.split(whereSeparator: \.isNewline).map {
            $0.trimmingCharacters(in: .whitespaces)
        }
        return result.exit == 0 && !result.timedOut
            && lines.contains { $0.hasSuffix(": accepted") }
            && lines.contains("source=Notarized Developer ID")
    }

    /// The mount point in `hdiutil attach -plist`'s stdout: the one entity that has one. stderr is
    /// never read, as macOS 27 prints a deprecation warning there on success.
    public static func mountPoint(attachPlist data: Data) -> String? {
        guard let plist = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
              let entities = plist["system-entities"] as? [[String: Any]]
        else { return nil }
        let points = entities.compactMap { $0["mount-point"] as? String }
        return points.count == 1 ? points[0] : nil
    }
}

/// How one tool run ended.
public struct ToolResult: Sendable, Equatable {
    public let exit: Int32
    public let stdout: Data
    public let stderr: String
    public let timedOut: Bool
    public let cancelled: Bool
    /// Why it could not start; nil once it ran.
    public let launchFailure: String?

    public init(
        exit: Int32, stdout: Data, stderr: String, timedOut: Bool = false, cancelled: Bool = false,
        launchFailure: String? = nil
    ) {
        self.exit = exit
        self.stdout = stdout
        self.stderr = stderr
        self.timedOut = timedOut
        self.cancelled = cancelled
        self.launchFailure = launchFailure
    }
}

/// Runs a tool to its end: an argv array, never a shell.
public protocol ToolRunning: Sendable {
    func run(_ tool: URL, _ arguments: [String], timeout: Duration) async -> ToolResult
}

/// Spawns the tool with a fixed environment, stdin `/dev/null` and a time-out; a cancelled task
/// stops it (SIGTERM, then SIGKILL).
public struct ProcessToolRunner: ToolRunning {
    public let environment: [String: String]

    public init(environment: [String: String]) {
        self.environment = environment
    }

    public func run(_ tool: URL, _ arguments: [String], timeout: Duration) async -> ToolResult {
        let child = ChildProcess(maxOutputBytes: 4 << 20, killGrace: .seconds(5), lines: nil)
        do {
            try child.launch(tool, arguments, environment: environment, mergeStderr: false)
        } catch {
            return ToolResult(exit: -1, stdout: Data(), stderr: "", launchFailure: error.localizedDescription)
        }
        let timer = Task.detached {
            try? await Task.sleep(for: timeout)
            if !Task.isCancelled { child.stop(.timedOut) }
        }
        let result = await withTaskCancellationHandler {
            await child.finished()
        } onCancel: {
            child.stop(.cancelled)
        }
        timer.cancel()
        return ToolResult(
            exit: result.exit, stdout: result.stdout,
            stderr: String(decoding: result.stderr, as: UTF8.self),
            timedOut: result.stopped == .timedOut, cancelled: result.stopped == .cancelled
        )
    }
}
