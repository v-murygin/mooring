import Foundation
import Testing
import WMKit

struct WmCommandTests {
    private let server = URL(string: "https://agents.example.com")!
    private let launcher = URL(fileURLWithPath: "/Applications/Mooring.app/Contents/MacOS/agent-launcher")

    @Test func everyAddedCommandHasItsArgvAndTimeout() {
        let table: [(WmCommand, [String], Duration)] = [
            (.toolsLatest, ["tools", "latest", "--json"], .seconds(30)),
            (.accountsSwitch(number: 2), ["accounts", "switch", "2", "--json"], .seconds(40)),
            (.machineRename(name: "Studio -- upstairs"),
             ["machine", "rename", "Studio -- upstairs", "--json"], .seconds(30)),
            (.join(server: server, name: "MacBook"),
             ["join", "--server", "https://agents.example.com", "--name", "MacBook", "--json"], .seconds(660)),
            (.agentsCheck(command: ["goose", "acp", "--", "x"], env: ["B": "2", "A": "1 2"]),
             ["agents", "check", "--env", "A=1 2", "--env", "B=2", "--json", "--", "goose", "acp", "--", "x"],
             .seconds(30)),
        ]
        for (command, argv, timeout) in table {
            #expect(command.argv == argv)
            #expect(command.timeout == timeout)
        }
    }

    @Test func installHasThreeLauncherForms() {
        #expect(WmCommand.install(watchdog: true).argv == ["install", "--watchdog"])
        #expect(WmCommand.install(watchdog: true, launcher: .keep) == .install(watchdog: true))
        #expect(WmCommand.install(watchdog: true, launcher: .use(launcher)).argv
            == ["install", "--watchdog", "--launcher", "/Applications/Mooring.app/Contents/MacOS/agent-launcher"])
        #expect(WmCommand.install(watchdog: false, launcher: .use(launcher)).argv
            == ["install", "--launcher", "/Applications/Mooring.app/Contents/MacOS/agent-launcher"])
        #expect(WmCommand.install(watchdog: true, launcher: .noLauncher).argv == ["install", "--watchdog", "--no-launcher"])
        #expect(WmCommand.install(watchdog: false, launcher: .noLauncher).argv == ["install", "--no-launcher"])
        for choice in [LauncherChoice.keep, .use(launcher), .noLauncher] {
            #expect(WmCommand.install(watchdog: true, launcher: choice).timeout == .seconds(120))
            #expect(WmCommand.install(watchdog: true, launcher: choice).streams)
        }
        #expect(WmCommand.install(watchdog: true, launcher: .noLauncher).joinKey
            != WmCommand.install(watchdog: true, launcher: .keep).joinKey)
    }

    @Test func joinStreamsAndTheOthersAnswerOnce() {
        #expect(WmCommand.join(server: server, name: "MacBook").streams)
        #expect(!WmCommand.toolsLatest.streams)
        #expect(!WmCommand.accountsSwitch(number: 1).streams)
        #expect(!WmCommand.machineRename(name: "MacBook").streams)
    }

    @Test func aStreamedJoinRunsTheWmFileWithItsArgvAndDeliversEachLine() async throws {
        let fake = try FakeWm("""
            echo '{"t": "waiting", "reachable": true}'
            echo '{"t": "waiting", "reachable": false}'
            exit 1
            """)
        let wm = WmClient(wm: fake.url, home: fake.folder.url, user: "owner", sshAuthSock: nil)
        var items: [WmStreamItem] = []
        for await item in wm.stream(.join(server: server, name: "MacBook")) {
            items.append(item)
        }
        #expect(fake.calls() == ["join|--server|https://agents.example.com|--name|MacBook|--json|"])
        #expect(items.count == 3)
        #expect(items.first == .join(.waiting(reachable: true)))
        guard case .end(.answer(_, let exit)) = items.last else {
            Issue.record("the stream did not end with an answer: \(items)")
            return
        }
        #expect(exit == 1)
    }
}
