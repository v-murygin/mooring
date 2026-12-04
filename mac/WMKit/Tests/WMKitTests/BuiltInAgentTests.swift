import Foundation
import Testing
import WMKit

struct BuiltInAgentTests {
    /// A Tether.app with its agent, and a ~/.local/bin, in a temp folder.
    static func world() throws -> (TempFolder, app: URL, bin: URL) {
        let folder = TempFolder()
        let app = folder.url.appending(path: "Applications/Tether.app")
        let tether = BuiltInAgent.tether(appBundle: app)
        try FileManager.default.createDirectory(at: tether.deletingLastPathComponent(), withIntermediateDirectories: true)
        try "#!/bin/sh\n".write(to: tether, atomically: true, encoding: .utf8)
        let bin = folder.url.appending(path: "home/.local/bin")
        try FileManager.default.createDirectory(at: bin, withIntermediateDirectories: true)
        return (folder, app, bin)
    }

    @Test func aLinkIntoThisAppIsTheBuiltInAgentInUse() throws {
        let (folder, app, bin) = try Self.world()
        let link = bin.appending(path: "tether")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: BuiltInAgent.tether(appBundle: app))
        #expect(BuiltInAgent.use(located: link, appBundle: app, isExecutable: { _ in true }) == .inUse)
        _ = folder
    }

    @Test func anotherInstallIsNamedAndNoneMeansNotInstalled() throws {
        let (folder, app, bin) = try Self.world()
        let uv = bin.appending(path: "tether")
        try "uv".write(to: uv, atomically: true, encoding: .utf8)
        #expect(BuiltInAgent.use(located: uv, appBundle: app, isExecutable: { _ in true }) == .other(uv))
        #expect(BuiltInAgent.use(located: nil, appBundle: app, isExecutable: { _ in true }) == .notInstalled)
        _ = folder
    }

    @Test func anAppWithoutAnAgentHasNone() throws {
        let (folder, app, _) = try Self.world()
        #expect(BuiltInAgent.use(located: nil, appBundle: app, isExecutable: { _ in false }) == .absent)
        _ = folder
    }

    @Test func theLineNamesTheOtherInstallFromHome() {
        let home = URL(fileURLWithPath: "/Users/owner")
        let line = BuiltInAgent.otherLine(URL(fileURLWithPath: "/Users/owner/.local/bin/tether"), home: home)
        #expect(line.hasPrefix("This Mac runs the agent at ~/.local/bin/tether. "))
    }
}
