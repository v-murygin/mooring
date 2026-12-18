import Darwin
import Foundation
import os
import Synchronization

/// Runs `wm` subcommands: an absolute path and an argv array, never a shell, a fixed environment,
/// stdin `/dev/null`, a time-out per command, and one run per join key in flight.
public actor WmClient {
    /// The time between SIGTERM and SIGKILL when the app stops a command.
    public static let killGrace: Duration = .seconds(5)
    /// `mooring join` holds a stop while it creates the request (a 10 s time-out per socket
    /// operation), then sends the cancel; killing it sooner would leave the request in the panel
    /// until it expires.
    public static let joinKillGrace: Duration = .seconds(15)
    public static let defaultMaxOutputBytes = 8 << 20

    nonisolated let wm: URL
    private let environment: [String: String]
    private let maxOutputBytes: Int
    private let killGrace: Duration
    private let timeout: @Sendable (WmCommand) -> Duration
    private var joined: [String: (id: UUID, task: Task<WmOutcome, Never>)] = [:]
    private var running: [UUID: (key: String, child: ChildProcess)] = [:]
    /// Streams whose reader went away before their child started.
    private var abandoned: Set<UUID> = []

    public init(
        wm: URL,
        home: URL,
        user: String,
        sshAuthSock: String?,
        maxOutputBytes: Int = defaultMaxOutputBytes,
        killGrace: Duration = killGrace,
        timeout: (@Sendable (WmCommand) -> Duration)? = nil
    ) {
        self.wm = wm
        var environment = [
            "HOME": home.standardizedFileURL.path,
            "USER": user,
            "LANG": "en_US.UTF-8",
            "PATH": WmLocator.launchdPath(home: home),
        ]
        // uv fetches the private repo over ssh during an agent update.
        environment["SSH_AUTH_SOCK"] = sshAuthSock
        self.environment = environment
        self.maxOutputBytes = maxOutputBytes
        self.killGrace = killGrace
        self.timeout = timeout ?? { $0.timeout }
    }

    /// Runs `command` to its end; a call while one with the same join key runs gets that
    /// call's outcome. A `fresh` call never joins one already running, so an answer read after
    /// an action describes the state after it; later calls join the fresh one.
    public func run(_ command: WmCommand, fresh: Bool = false) async -> WmOutcome {
        let key = command.joinKey
        if !fresh, let inFlight = joined[key] {
            return await inFlight.task.value
        }
        let id = UUID()
        let task = Task { await self.execute(command, id: id, lines: nil) }
        joined[key] = (id, task)
        let outcome = await task.value
        if joined[key]?.id == id {
            joined[key] = nil
        }
        return outcome
    }

    /// Runs `command` and yields its stdout line by line, then the outcome. Streams never join.
    /// A reader that stops listening stops the command too.
    public nonisolated func stream(_ command: WmCommand) -> AsyncStream<WmStreamItem> {
        let id = UUID()
        return AsyncStream { continuation in
            continuation.onTermination = { termination in
                if case .cancelled = termination {
                    Task { await self.abandon(id) }
                }
            }
            Task {
                let outcome = await self.execute(command, id: id) { line in
                    continuation.yield(Self.item(line, of: command))
                }
                continuation.yield(.end(outcome))
                continuation.finish()
            }
        }
    }

    /// SIGTERM to every running call with this key, then SIGKILL after the grace time.
    public func cancel(joinKey: String) {
        for entry in running.values where entry.key == joinKey {
            entry.child.stop(.cancelled)
        }
    }

    private func abandon(_ id: UUID) {
        if let entry = running[id] {
            entry.child.stop(.cancelled)
        } else {
            abandoned.insert(id)
        }
    }

    private func execute(
        _ command: WmCommand, id: UUID, lines: (@Sendable (Data) -> Void)?
    ) async -> WmOutcome {
        defer { abandoned.remove(id) }
        guard FileManager.default.isExecutableFile(atPath: wm.path) else {
            Self.log(command, .notFound)
            return .notFound
        }
        let child = ChildProcess(
            maxOutputBytes: maxOutputBytes, killGrace: Self.killGrace(for: command, normal: killGrace), lines: lines
        )
        do {
            try child.launch(
                wm, command.argv, environment: environment, mergeStderr: command.mergesStderr
            )
        } catch {
            let outcome: WmOutcome = FileManager.default.isExecutableFile(atPath: wm.path)
                ? .launchFailed(error.localizedDescription) : .notFound
            Self.log(command, outcome)
            return outcome
        }
        running[id] = (command.joinKey, child)
        if abandoned.contains(id) {
            child.stop(.cancelled)
        }
        let limit = timeout(command)
        let timer = Task.detached {
            try? await Task.sleep(for: limit)
            if !Task.isCancelled { child.stop(.timedOut) }
        }
        let result = await child.finished()
        timer.cancel()
        running[id] = nil
        let outcome = Self.outcome(command, result, timeout: limit, maxOutputBytes: maxOutputBytes)
        Self.log(command, outcome)
        return outcome
    }

    /// The time between SIGTERM and SIGKILL for `command`.
    public static func killGrace(for command: WmCommand, normal: Duration) -> Duration {
        if case .join = command { return joinKillGrace }
        return normal
    }

    private static func outcome(
        _ command: WmCommand, _ result: ChildProcess.Result, timeout: Duration, maxOutputBytes: Int
    ) -> WmOutcome {
        switch result.stopped {
        case .timedOut: return .timedOut(Int(timeout.components.seconds))
        case .cancelled: return .cancelled
        case .overflow: return .malformed("more than \(maxOutputBytes) bytes of output")
        case nil: break
        }
        let stderr = String(decoding: result.stderr, as: UTF8.self)
        if result.exit == 2, stderr.hasPrefix("usage:") {
            return command == .status
                ? .preContract : .usage(stderr.trimmingCharacters(in: .whitespacesAndNewlines))
        }
        if command.answersJSON, !command.streams,
           !((try? JSONSerialization.jsonObject(with: result.stdout)) is [String: Any]) {
            let what = result.stdout.isEmpty ? "no output" : "not JSON"
            return .malformed("\(what) (exit \(result.exit))")
        }
        return .answer(result.stdout, exit: result.exit)
    }

    /// A join line is read only as a join line: its done line would also pass for a tool run's.
    private static func item(_ line: Data, of command: WmCommand) -> WmStreamItem {
        let decoder = ContractDecoder.make()
        if case .join = command {
            if let event = try? decoder.decode(JoinEvent.self, from: line) {
                return .join(event)
            }
        } else if let event = try? decoder.decode(ToolRunEvent.self, from: line) {
            return .event(event)
        }
        return .text(String(decoding: line, as: UTF8.self))
    }

    private static let logger = Logger(
        subsystem: Bundle.main.bundleIdentifier ?? AppIdentity.bundleID, category: "wm"
    )

    /// Kinds and exit codes only: wm's output never enters the log.
    private static func log(_ command: WmCommand, _ outcome: WmOutcome) {
        let name = command.logName
        switch outcome {
        case .answer(_, let exit):
            logger.debug("wm \(name, privacy: .public): exit \(exit)")
        case .preContract, .usage, .notFound, .cancelled, .refused:
            logger.info("wm \(name, privacy: .public): \(outcome.problem ?? "", privacy: .public)")
        case .timedOut, .launchFailed, .malformed:
            logger.error("wm \(name, privacy: .public): \(outcome.problem ?? "", privacy: .public)")
        }
    }
}

/// One child process and its pipes, read off the main actor on the pipes' own queues.
final class ChildProcess: Sendable {
    enum StopReason: Sendable {
        case timedOut
        case cancelled
        case overflow
    }

    struct Result: Sendable {
        var stdout: Data
        var stderr: Data
        /// The exit code, or minus the signal that ended it.
        var exit: Int32
        var stopped: StopReason?
    }

    private struct State {
        var stdout = Data()
        var stderr = Data()
        var partialLine = Data()
        var stdoutOpen = true
        var stderrOpen = true
        var exit: Int32?
        var pid: pid_t = 0
        /// Held until the end, with its pipes.
        var process: Process?
        var pipes: [Pipe] = []
        var stopped: StopReason?
        var result: Result?
        var waiter: CheckedContinuation<Result, Never>?
    }

    /// stderr is kept only to recognise a usage error.
    private static let stderrLimit = 64 << 10
    /// How long the pipes may stay open after the process ended: a grandchild that keeps
    /// them open must not hold the answer back.
    private static let drainLimit: TimeInterval = 1

    private let state = Mutex(State())
    private let maxOutputBytes: Int
    private let killGrace: Duration
    private let lines: (@Sendable (Data) -> Void)?

    init(maxOutputBytes: Int, killGrace: Duration, lines: (@Sendable (Data) -> Void)?) {
        self.maxOutputBytes = maxOutputBytes
        self.killGrace = killGrace
        self.lines = lines
    }

    func launch(
        _ program: URL, _ arguments: [String], environment: [String: String], mergeStderr: Bool
    ) throws {
        let process = Process()
        process.executableURL = program
        process.arguments = arguments
        process.environment = environment
        process.currentDirectoryURL = URL(fileURLWithPath: "/", isDirectory: true)
        process.standardInput = FileHandle.nullDevice
        let stdout = Pipe()
        let stderr = mergeStderr ? stdout : Pipe()
        process.standardOutput = stdout
        process.standardError = stderr
        read(stdout, stdout: true)
        if mergeStderr {
            state.withLock { $0.stderrOpen = false }
        } else {
            read(stderr, stdout: false)
        }
        process.terminationHandler = { [self] ended in
            let code = ended.terminationStatus
            exited(ended.terminationReason == .uncaughtSignal ? -code : code)
        }
        do {
            try process.run()
        } catch {
            stdout.fileHandleForReading.readabilityHandler = nil
            stderr.fileHandleForReading.readabilityHandler = nil
            throw error
        }
        let pid = process.processIdentifier
        let pipes = mergeStderr ? [stdout] : [stdout, stderr]
        state.withLock { state in
            state.pid = pid
            state.process = process
            state.pipes = pipes
        }
    }

    func finished() async -> Result {
        await withCheckedContinuation { continuation in
            state.withLock { state in
                if let result = state.result {
                    continuation.resume(returning: result)
                } else {
                    state.waiter = continuation
                }
            }
        }
    }

    /// SIGTERM now, SIGKILL after the grace time if it still runs. Both go to the child's
    /// process group (`Process` makes the child its leader), so a script's own children stop too.
    func stop(_ reason: StopReason) {
        let pid: pid_t? = state.withLock { state in
            guard state.result == nil else { return nil }
            if state.stopped == nil { state.stopped = reason }
            return state.exit == nil && state.pid > 0 ? state.pid : nil
        }
        guard let pid else { return }
        Self.signal(pid, SIGTERM)
        let grace = Double(killGrace.components.seconds) + Double(killGrace.components.attoseconds) / 1e18
        DispatchQueue.global().asyncAfter(deadline: .now() + grace) { [self] in
            if state.withLock({ $0.exit == nil }) {
                Self.signal(pid, SIGKILL)
            }
        }
    }

    private static func signal(_ pid: pid_t, _ signal: Int32) {
        if kill(-pid, signal) != 0 {
            kill(pid, signal)
        }
    }

    private func read(_ pipe: Pipe, stdout: Bool) {
        pipe.fileHandleForReading.readabilityHandler = { [self] handle in
            let data = handle.availableData
            if data.isEmpty {
                handle.readabilityHandler = nil
                closed(stdout: stdout)
            } else {
                received(data, stdout: stdout)
            }
        }
    }

    private func received(_ data: Data, stdout: Bool) {
        let overflow = state.withLock { state -> Bool in
            guard state.result == nil else { return false }
            guard stdout else {
                state.stderr.append(data.prefix(max(0, Self.stderrLimit - state.stderr.count)))
                return false
            }
            guard let lines else {
                guard state.stdout.count + data.count <= maxOutputBytes else { return state.stopped == nil }
                state.stdout.append(data)
                return false
            }
            state.partialLine.append(data)
            while let end = state.partialLine.firstIndex(of: 0x0A) {
                let line = state.partialLine[state.partialLine.startIndex..<end]
                if !line.isEmpty {
                    state.stdout = Data(line)
                    lines(Data(line))
                }
                state.partialLine = Data(state.partialLine[(end + 1)...])
            }
            return state.partialLine.count > maxOutputBytes && state.stopped == nil
        }
        if overflow { stop(.overflow) }
    }

    private func closed(stdout: Bool) {
        state.withLock { state in
            if stdout { state.stdoutOpen = false } else { state.stderrOpen = false }
            finishIfDone(&state)
        }
    }

    private func exited(_ code: Int32) {
        state.withLock { state in
            state.exit = code
            finishIfDone(&state)
        }
        DispatchQueue.global().asyncAfter(deadline: .now() + Self.drainLimit) { [self] in
            state.withLock { state in
                state.stdoutOpen = false
                state.stderrOpen = false
                finishIfDone(&state)
            }
        }
    }

    private func finishIfDone(_ state: inout State) {
        guard state.result == nil, let exit = state.exit, !state.stdoutOpen, !state.stderrOpen else { return }
        if let lines, !state.partialLine.isEmpty {
            state.stdout = state.partialLine
            lines(state.partialLine)
            state.partialLine = Data()
        }
        let result = Result(stdout: state.stdout, stderr: state.stderr, exit: exit, stopped: state.stopped)
        state.result = result
        for pipe in state.pipes {
            pipe.fileHandleForReading.readabilityHandler = nil
        }
        state.pipes = []
        state.process = nil
        state.waiter?.resume(returning: result)
        state.waiter = nil
    }
}
