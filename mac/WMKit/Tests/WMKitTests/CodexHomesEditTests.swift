import Foundation
import Testing
import WMKit

struct CodexHomesEditTests {
    private let folder = TempFolder()

    private func subfolder(_ name: String) throws -> URL {
        let url = folder.url.appending(path: name, directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    @Test func addsAbsoluteExistingFolder() throws {
        let second = try subfolder("codex-2")
        let homes = ["/Users/owner/.codex"]

        let added = try #require(CodexHomesEdit.add(second, to: homes))

        #expect(added.count == 2)
        #expect(added[0] == "/Users/owner/.codex")
        #expect(added[1] == second.standardizedFileURL.path)
        #expect(!added[1].hasSuffix("/"))
    }

    @Test func refusesDuplicateAndRelative() throws {
        let second = try subfolder("codex-2")
        let listed = [second.path]

        #expect(CodexHomesEdit.add(second, to: listed) == nil)
        #expect(CodexHomesEdit.add(second.appending(path: "x/.."), to: listed) == nil)
        #expect(CodexHomesEdit.add(try #require(URL(string: "codex-2")), to: []) == nil)
        #expect(CodexHomesEdit.add(URL(fileURLWithPath: "codex-2", relativeTo: folder.url), to: []) == nil)
        #expect(CodexHomesEdit.add(folder.url.appending(path: "missing"), to: []) == nil)
        let file = folder.file("plain")
        try Data().write(to: file)
        #expect(CodexHomesEdit.add(file, to: []) == nil)
    }

    @Test func aTildeHomeIsTheSameFolder() throws {
        let home = FileManager.default.homeDirectoryForCurrentUser

        #expect(CodexHomesEdit.add(home, to: ["~"]) == nil)
    }

    @Test func moveToTopReorders() {
        let homes = ["/a", "/b", "/c"]

        #expect(CodexHomesEdit.moveToTop(at: 2, in: homes) == ["/c", "/a", "/b"])
        #expect(CodexHomesEdit.moveToTop(at: 0, in: homes) == homes)
        #expect(CodexHomesEdit.moveToTop(at: 3, in: homes) == homes)
        #expect(CodexHomesEdit.remove(at: 1, from: homes) == ["/a", "/c"])
        #expect(CodexHomesEdit.remove(at: -1, from: homes) == homes)
    }

    @Test func neverRemovesTheLastHome() {
        #expect(CodexHomesEdit.remove(at: 0, from: ["/a"]) == ["/a"])
        #expect(CodexHomesEdit.remove(at: 0, from: ["/a", "/b"]) == ["/b"])
    }

    @Test func aSymlinkToAListedFolderIsADuplicate() throws {
        let real = try subfolder("codex-real")
        let link = folder.url.appending(path: "codex-link")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: real)

        #expect(CodexHomesEdit.add(link, to: [real.path]) == nil)
        #expect(CodexHomesEdit.add(real, to: [link.path]) == nil)
        #expect(CodexHomesEdit.add(URL(fileURLWithPath: "/private/tmp"), to: ["/tmp"]) == nil)
    }

    @Test func storesThePathPickedNotTheResolvedOne() throws {
        let real = try subfolder("codex-real")
        let link = folder.url.appending(path: "codex-link")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: real)

        let added = try #require(CodexHomesEdit.add(link, to: ["/Users/owner/.codex"]))

        #expect(added.last == link.standardizedFileURL.path)
    }

    @Test func removeConfirmNamesTheLiveSessions() {
        let none = CodexHomesEdit.removeConfirm(home: "/Users/owner/codex-2", liveSessions: 0)
        let one = CodexHomesEdit.removeConfirm(home: "/Users/owner/codex-2", liveSessions: 1)
        let three = CodexHomesEdit.removeConfirm(home: "/Users/owner/codex-2", liveSessions: 3)

        #expect(none.title == "Remove the Codex folder /Users/owner/codex-2?")
        #expect(none.message == "New Codex sessions stop using it. The folder and its sign-in stay on disk.")
        #expect(none.button == "Remove")
        #expect(one.message.hasPrefix("1 session is live on this Mac;"))
        #expect(three.message.hasPrefix("3 sessions are live on this Mac;"))
        #expect(three.message.hasSuffix("The folder and its sign-in stay on disk."))
    }
}
