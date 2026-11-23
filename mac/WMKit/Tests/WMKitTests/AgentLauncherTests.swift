import Darwin
import Foundation
import Testing

/// Runs the `agent-launcher` binary built next to this test bundle with a fake child script.
struct AgentLauncherTests {
    private let folder = TempFolder()

    @Test(arguments: [Int32(0), 1, 3])
    func exitCodesPassThrough(code: Int32) throws {
        let child = try FakeChild(in: folder, "exit \(code)")

        let run = try LauncherRun(folder: folder, [child.path, "agent"])

        #expect(try #require(run.wait()) == .exited(code))
        #expect(run.stderr() == "")
    }

    @Test(arguments: [SIGKILL, SIGTERM])
    func aSignalKilledChildIsReRaised(signal: Int32) throws {
        let child = try FakeChild(in: folder, "kill -\(signal) $$\nsleep 5")

        let run = try LauncherRun(folder: folder, [child.path, "agent"])

        #expect(try #require(run.wait()) == .signaled(signal))
    }

    @Test(arguments: [SIGTERM, SIGINT, SIGHUP, SIGQUIT])
    func theSignalIsForwardedToTheChild(signal: Int32) throws {
        let child = try FakeChild(in: folder, """
            trap 'echo got > "$DIR/got"; exit 7' \(signal)
            echo $$ > "$DIR/ready"
            while [ -d "$DIR" ]; do sleep 0.05; done
            """)
        let run = try LauncherRun(folder: folder, [child.path, "agent"])
        _ = try #require(child.waitForReady())

        kill(run.pid, signal)

        #expect(try #require(run.wait()) == .exited(7))
        #expect(child.text("got") == "got\n")
    }

    @Test func sigpipeIsIgnored() throws {
        let child = try FakeChild(in: folder, """
            echo $$ > "$DIR/ready"
            while [ -d "$DIR" ] && [ ! -f "$DIR/go" ]; do sleep 0.05; done
            exit 5
            """)
        let run = try LauncherRun(folder: folder, [child.path, "watchdog"])
        _ = try #require(child.waitForReady())

        kill(run.pid, SIGPIPE)
        usleep(300_000)

        #expect(run.isRunning())
        try Data().write(to: folder.file("go"))
        #expect(try #require(run.wait()) == .exited(5))
    }

    @Test func theChildKeepsTheDefaultSigpipe() throws {
        let child = try FakeChild(in: folder, """
            echo $$ > "$DIR/ready"
            while [ -d "$DIR" ]; do sleep 0.05; done
            """)
        let run = try LauncherRun(folder: folder, [child.path, "agent"])
        let childPID = try #require(child.waitForReady())

        kill(childPID, SIGPIPE)

        #expect(try #require(run.wait()) == .signaled(SIGPIPE))
    }

    enum BadArgv: String, CaseIterable {
        case noArgs, relativePath, notExecutable, directory, runSubcommand, threeArgs
    }

    @Test(arguments: BadArgv.allCases)
    func badArgvExits64WithOneStderrLine(_ bad: BadArgv) throws {
        let child = try FakeChild(in: folder, "echo ran > \"$DIR/ran\"")
        let plain = folder.file("plain")
        try "#!/bin/sh\necho ran > \"$DIR/ran\"\n".write(to: plain, atomically: true, encoding: .utf8)
        let argv: [String] = switch bad {
        case .noArgs: []
        case .relativePath: ["child", "agent"]
        case .notExecutable: [plain.path, "agent"]
        case .directory: [folder.url.path, "agent"]
        case .runSubcommand: [child.path, "run"]
        case .threeArgs: [child.path, "agent", "watchdog"]
        }

        let run = try LauncherRun(folder: folder, argv, cwd: folder.url)

        #expect(try #require(run.wait()) == .exited(64))
        let stderr = run.stderr()
        #expect(stderr.hasSuffix("\n"))
        #expect(stderr.filter { $0 == "\n" }.count == 1)
        #expect(stderr.count > 1)
        #expect(child.text("ran") == nil)
    }

    @Test func aChildThatCannotStartExits71WithOneStderrLine() throws {
        let child = try FakeChild(in: folder, "exit 0", interpreter: "/nonexistent/wm-test-python")

        let run = try LauncherRun(folder: folder, [child.path, "agent"])

        #expect(try #require(run.wait()) == .exited(71))
        #expect(run.stderr() == "agent-launcher: cannot start \(child.path): No such file or directory\n")
    }

    @Test func wmLauncherPidIsTheLaunchersPid() throws {
        let child = try FakeChild(in: folder, """
            echo "$WM_LAUNCHER_PID $PPID $# $1 $WM_TEST_KEPT" > "$DIR/out"
            """)

        let run = try LauncherRun(
            folder: folder, [child.path, "watchdog"],
            environment: ["WM_LAUNCHER_PID": "1", "WM_TEST_KEPT": "kept"]
        )

        #expect(try #require(run.wait()) == .exited(0))
        #expect(child.text("out") == "\(run.pid) \(run.pid) 1 watchdog kept\n")
    }

    @Test func theChildIsInTheLaunchersProcessGroup() throws {
        let child = try FakeChild(in: folder, """
            echo $$ > "$DIR/ready"
            while [ -d "$DIR" ] && [ ! -f "$DIR/go" ]; do sleep 0.05; done
            """)
        let run = try LauncherRun(folder: folder, [child.path, "agent"])
        let childPID = try #require(child.waitForReady())

        let groups = (launcher: getpgid(run.pid), child: getpgid(childPID))
        try Data().write(to: folder.file("go"))

        #expect(groups.child == groups.launcher)
        #expect(groups.child != childPID)
        #expect(try #require(run.wait()) == .exited(0))
    }
}

/// The child the launcher starts: a `/bin/sh` script; `$DIR` is its folder.
private struct FakeChild {
    let folder: TempFolder
    var path: String { folder.file("child").path }

    init(in folder: TempFolder, _ body: String, interpreter: String = "/bin/sh") throws {
        self.folder = folder
        let url = folder.file("child")
        try "#!\(interpreter)\nDIR='\(folder.url.path)'\n\(body)\n".write(to: url, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: url.path)
    }

    func text(_ name: String) -> String? {
        try? String(contentsOf: folder.file(name), encoding: .utf8)
    }

    /// The child's pid once it wrote `ready`.
    func waitForReady() -> pid_t? {
        let deadline = Date().addingTimeInterval(10)
        while Date() < deadline {
            if let text = text("ready"), text.hasSuffix("\n"), let pid = pid_t(text.dropLast()) { return pid }
            usleep(10_000)
        }
        return nil
    }
}

/// One run of the launcher binary, spawned with every signal at its default and none blocked, so
/// the launcher's own handling is what the tests see.
private final class LauncherRun {
    enum End: Equatable {
        case exited(Int32)
        case signaled(Int32)
    }

    static let binary = Bundle(for: LauncherRun.self).bundleURL
        .deletingLastPathComponent().appending(path: "agent-launcher")

    let pid: pid_t
    private let stderrFile: URL
    private var end: End?

    init(folder: TempFolder, _ arguments: [String], environment: [String: String] = [:], cwd: URL? = nil) throws {
        stderrFile = folder.file("launcher-stderr")
        var fileActions = posix_spawn_file_actions_t(nil as OpaquePointer?)
        posix_spawn_file_actions_init(&fileActions)
        defer { posix_spawn_file_actions_destroy(&fileActions) }
        posix_spawn_file_actions_addopen(&fileActions, 0, "/dev/null", O_RDONLY, 0)
        posix_spawn_file_actions_addopen(&fileActions, 1, "/dev/null", O_WRONLY, 0)
        posix_spawn_file_actions_addopen(&fileActions, 2, stderrFile.path, O_WRONLY | O_CREAT | O_TRUNC, 0o600)
        if let cwd { posix_spawn_file_actions_addchdir_np(&fileActions, cwd.path) }

        var attributes = posix_spawnattr_t(nil as OpaquePointer?)
        posix_spawnattr_init(&attributes)
        defer { posix_spawnattr_destroy(&attributes) }
        var none = sigset_t()
        sigemptyset(&none)
        var all = sigset_t()
        sigfillset(&all)
        posix_spawnattr_setsigmask(&attributes, &none)
        posix_spawnattr_setsigdefault(&attributes, &all)
        posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF))

        let argv = [Self.binary.path] + arguments
        let env = ["PATH": "/usr/bin:/bin"].merging(environment) { $1 }.map { "\($0)=\($1)" }
        var cArgv = argv.map { strdup($0) } + [nil]
        var cEnv = env.map { strdup($0) } + [nil]
        defer { (cArgv + cEnv).forEach { free($0) } }

        var pid: pid_t = 0
        let status = posix_spawn(&pid, Self.binary.path, &fileActions, &attributes, &cArgv, &cEnv)
        guard status == 0 else { throw POSIXError(POSIXErrorCode(rawValue: status) ?? .EINVAL) }
        self.pid = pid
    }

    /// How the launcher ended; nil (and the launcher killed) when it runs past the timeout.
    func wait(timeout: TimeInterval = 10) -> End? {
        if let end { return end }
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if let end = poll() { return end }
            usleep(10_000)
        }
        kill(pid, SIGKILL)
        _ = poll(options: 0)
        return nil
    }

    func isRunning() -> Bool {
        poll() == nil
    }

    func stderr() -> String {
        (try? String(contentsOf: stderrFile, encoding: .utf8)) ?? ""
    }

    private func poll(options: Int32 = WNOHANG) -> End? {
        if let end { return end }
        var status: Int32 = 0
        guard waitpid(pid, &status, options) == pid else { return nil }
        let signal = status & 0x7f
        end = signal == 0 ? .exited((status >> 8) & 0xff) : .signaled(signal)
        return end
    }

    deinit {
        if end == nil {
            kill(pid, SIGKILL)
            _ = poll(options: 0)
        }
    }
}
