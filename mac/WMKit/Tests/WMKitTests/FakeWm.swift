import Foundation
import WMKit

/// A folder in the temp directory, removed when the value is released.
final class TempFolder: @unchecked Sendable {
    let url: URL

    init() {
        url = FileManager.default.temporaryDirectory
            .appending(path: "wm-test-\(UUID().uuidString)", directoryHint: .isDirectory)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
    }

    func file(_ name: String) -> URL {
        url.appending(path: name)
    }

    deinit {
        try? FileManager.default.removeItem(at: url)
    }
}

/// A throwaway `wm`: a `/bin/sh` script in its own temp folder. Every call appends its
/// arguments to `calls.log` in one write, one call per line, each argument followed by `|`.
/// `$DIR` in a body is the script's folder.
final class FakeWm: @unchecked Sendable {
    let folder = TempFolder()
    var url: URL { folder.file("wm") }

    init(_ body: String) throws {
        try write(body)
    }

    /// A `wm` that prints `json` and exits with `exit`.
    convenience init(answering json: String, exit: Int32 = 0) throws {
        try self.init("cat \"$DIR/answer.json\"\nexit \(exit)")
        try answer(json)
    }

    func write(_ body: String) throws {
        let script = """
            #!/bin/sh
            DIR='\(folder.url.path)'
            CALL=$(printf '%s|' "$@")
            echo "$CALL" >> "$DIR/calls.log"
            \(body)

            """
        let temp = folder.file(".wm.tmp")
        try script.write(to: temp, atomically: false, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: temp.path)
        // A rename, so a call that starts now runs the old script or the new one, never half.
        guard rename(temp.path, url.path) == 0 else { throw CocoaError(.fileWriteUnknown) }
    }

    func answer(_ json: String, as name: String = "answer.json") throws {
        try json.write(to: folder.file(name), atomically: true, encoding: .utf8)
    }

    func calls() -> [String] {
        let text = (try? String(contentsOf: folder.file("calls.log"), encoding: .utf8)) ?? ""
        return text.split(separator: "\n").map(String.init)
    }

    func text(_ name: String) -> String? {
        try? String(contentsOf: folder.file(name), encoding: .utf8)
    }
}

/// The example answers in `mac/Contract`, which the agent's tests read too.
enum ContractFiles {
    static let macFolder = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
    static let folder = macFolder.appending(path: "Contract", directoryHint: .isDirectory)
    static let repoFolder = macFolder.deletingLastPathComponent()

    static func names() throws -> [String] {
        try FileManager.default.contentsOfDirectory(atPath: folder.path)
            .filter { $0.hasSuffix(".json") || $0.hasSuffix(".jsonl") }
            .sorted()
    }

    static func data(_ name: String) throws -> Data {
        try Data(contentsOf: folder.appending(path: name))
    }

    static func text(_ name: String) throws -> String {
        try String(contentsOf: folder.appending(path: name), encoding: .utf8)
    }

    static func lines(_ name: String) throws -> [Data] {
        try text(name).split(separator: "\n").map { Data($0.utf8) }
    }

    static func object(_ name: String) throws -> [String: Any] {
        try JSONSerialization.jsonObject(with: data(name)) as! [String: Any]
    }

    static func json(_ object: [String: Any]) throws -> Data {
        try JSONSerialization.data(withJSONObject: object)
    }

    /// The example file `name` decoded as `type`, with `change` applied to its JSON first.
    static func decode<T: Decodable>(
        _ type: T.Type, _ name: String, _ change: (inout [String: Any]) -> Void = { _ in }
    ) throws -> T {
        var value = try object(name)
        change(&value)
        return try ContractDecoder.make().decode(T.self, from: json(value))
    }
}

/// A flag an observation change sets from any thread.
final class Changed: @unchecked Sendable {
    private let lock = NSLock()
    private var flag = false

    var value: Bool { lock.withLock { flag } }

    func set() { lock.withLock { flag = true } }
}

/// Polls `condition` on the main actor until it holds or `timeout` passes.
@MainActor
func eventually(timeout: Duration = .seconds(3), _ condition: () -> Bool) async -> Bool {
    let clock = ContinuousClock()
    let deadline = clock.now + timeout
    while clock.now < deadline {
        if condition() { return true }
        try? await Task.sleep(for: .milliseconds(20))
    }
    return condition()
}

func utc(_ text: String) -> Date {
    try! Date(text, strategy: .iso8601)
}
