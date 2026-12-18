import Darwin

// agent-launcher <mooring absolute path> agent|watchdog
//
// Starts `<mooring> <subcommand>` in this process's group, forwards the stop signals to it and ends
// exactly as it ended, so launchd sees the agent's own exit. Prints nothing but usage errors and
// the one line that says why the child could not be started or waited for.

enum Launcher {
    static let forwarded = [SIGTERM, SIGINT, SIGHUP, SIGQUIT]
    static let subcommands = ["agent", "watchdog"]
    static let usage = "usage: agent-launcher <mooring absolute path> agent|watchdog"

    /// The running child, read by the signal handler; 0 before it starts.
    nonisolated(unsafe) static var child: pid_t = 0

    static func refuse(_ reason: String) -> Never {
        fputs("agent-launcher: \(reason) (\(usage))\n", stderr)
        exit(64)
    }

    /// One line in the agent's error log, then the exit launchd restarts.
    static func giveUp(_ what: String, _ mooring: String, _ code: Int32) -> Never {
        fputs("agent-launcher: \(what) \(mooring): \(String(cString: strerror(code)))\n", stderr)
        exit(EX_OSERR)
    }

    static func checkArguments(_ arguments: [String]) -> (mooring: String, subcommand: String) {
        guard arguments.count == 3 else { refuse("expected 2 arguments, got \(arguments.count - 1)") }
        let mooring = arguments[1], subcommand = arguments[2]
        guard mooring.hasPrefix("/") else { refuse("not an absolute path: \(mooring)") }
        var info = stat()
        guard stat(mooring, &info) == 0, info.st_mode & S_IFMT == S_IFREG, access(mooring, X_OK) == 0 else {
            refuse("not an executable file: \(mooring)")
        }
        guard subcommands.contains(subcommand) else { refuse("unknown subcommand: \(subcommand)") }
        return (mooring, subcommand)
    }

    static func signalSet(_ signals: [Int32]) -> sigset_t {
        var set = sigset_t()
        sigemptyset(&set)
        for signal in signals { sigaddset(&set, signal) }
        return set
    }

    /// The environment launchd gave this process, with `WM_LAUNCHER_PID` set to this pid.
    static func childEnvironment() -> [String] {
        var entries: [String] = []
        var cursor = environ
        while let entry = cursor.pointee {
            let text = String(cString: entry)
            if !text.hasPrefix("WM_LAUNCHER_PID=") { entries.append(text) }
            cursor += 1
        }
        entries.append("WM_LAUNCHER_PID=\(getpid())")
        return entries
    }

    static func spawn(_ mooring: String, _ subcommand: String) -> pid_t {
        var attributes = posix_spawnattr_t(nil as OpaquePointer?)
        posix_spawnattr_init(&attributes)
        defer { posix_spawnattr_destroy(&attributes) }
        var none = signalSet([])
        var reset = signalSet(forwarded + [SIGPIPE])
        posix_spawnattr_setsigmask(&attributes, &none)
        posix_spawnattr_setsigdefault(&attributes, &reset)
        posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF))

        let argv = [mooring, subcommand].map { strdup($0) } + [nil]
        let envp = childEnvironment().map { strdup($0) } + [nil]
        defer { (argv + envp).forEach { free($0) } }
        var pid: pid_t = 0
        let code = posix_spawn(&pid, mooring, nil, &attributes, argv, envp)
        guard code == 0 else { giveUp("cannot start", mooring, code) }
        return pid
    }

    /// Waits until the child has ended without reaping it, so a forwarded signal can never reach a
    /// recycled pid; then blocks the forwarded signals and reaps it.
    static func waitForChild(_ pid: pid_t, _ mooring: String, blocking: inout sigset_t) -> Int32 {
        var info = siginfo_t()
        while waitid(P_PID, id_t(pid), &info, WEXITED | WNOWAIT) == -1 {
            if errno != EINTR { giveUp("cannot wait for", mooring, errno) }
        }
        sigprocmask(SIG_BLOCK, &blocking, nil)
        var status: Int32 = 0
        while waitpid(pid, &status, 0) == -1 {
            if errno != EINTR { giveUp("cannot wait for", mooring, errno) }
        }
        return status
    }

    static func end(like status: Int32) -> Never {
        let signal = status & 0x7f
        guard signal != 0 else { exit((status >> 8) & 0xff) }
        Darwin.signal(signal, SIG_DFL)
        var only = signalSet([signal])
        sigprocmask(SIG_UNBLOCK, &only, nil)
        raise(signal)
        exit(128 + signal)
    }

    static func run() -> Never {
        let (mooring, subcommand) = checkArguments(CommandLine.arguments)
        signal(SIGPIPE, SIG_IGN)
        // Blocked until the child's pid is known, so no stop signal is lost or misdirected.
        var stops = signalSet(forwarded)
        sigprocmask(SIG_BLOCK, &stops, nil)
        for signal in forwarded {
            var action = sigaction()
            action.__sigaction_u.__sa_handler = { signal in
                if Launcher.child > 0 { kill(Launcher.child, signal) }
            }
            action.sa_flags = SA_RESTART
            sigaction(signal, &action, nil)
        }
        let pid = spawn(mooring, subcommand)
        child = pid
        sigprocmask(SIG_UNBLOCK, &stops, nil)
        end(like: waitForChild(pid, mooring, blocking: &stops))
    }
}

Launcher.run()
