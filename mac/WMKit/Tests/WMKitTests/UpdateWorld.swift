import CryptoKit
import Foundation
import WMKit

/// A throwaway install for the app updater: the app's own bundle in `Apps/`, a cache folder, the
/// release a fake `gh` hands out, the image a fake `hdiutil` "mounts", and fake `gh`, `spctl`,
/// `hdiutil` and `ditto` scripts. Every call appends `<tool>|<arg>|<arg>|...` to `calls.log`;
/// `answers/` holds what each tool answers.
final class UpdateWorld: @unchecked Sendable {
    let root = TempFolder()
    var apps: URL { root.url.appending(path: "Apps", directoryHint: .isDirectory) }
    var bundle: URL { apps.appending(path: "Mooring.app", directoryHint: .isDirectory) }
    var cache: URL { root.url.appending(path: "cache", directoryHint: .isDirectory) }
    var bin: URL { root.url.appending(path: "bin", directoryHint: .isDirectory) }
    var answers: URL { root.url.appending(path: "answers", directoryHint: .isDirectory) }
    var releaseFolder: URL { root.url.appending(path: "published", directoryHint: .isDirectory) }
    var image: URL { root.url.appending(path: "image", directoryHint: .isDirectory) }
    var gh: URL { bin.appending(path: "gh") }
    var tools: UpdateTools {
        UpdateTools(
            spctl: bin.appending(path: "spctl"), hdiutil: bin.appending(path: "hdiutil"),
            ditto: bin.appending(path: "ditto")
        )
    }

    static let bundleID = "com.murygin.workflow-murygin.app"
    /// The mount point the fake `hdiutil` makes inside the folder it is given.
    static let mountName = "dmg.AbCdEf"

    init(app: String = "0.5.0") throws {
        let manager = FileManager.default
        for folder in [apps, cache, bin, answers, releaseFolder, image] {
            try manager.createDirectory(at: folder, withIntermediateDirectories: true)
        }
        try Self.makeApp(at: bundle, version: app, id: Self.bundleID, payload: "the running app \(app)")
        try script("gh", Self.gh)
        try script("spctl", Self.spctl)
        try script("hdiutil", Self.hdiutil)
        try script("ditto", Self.ditto)
    }

    /// Publishes `version`: the release `gh release view` answers, the DMG and its `.sha256`, and
    /// the image that DMG mounts as.
    func publish(_ version: String, appVersion: String? = nil, id: String = bundleID, sum: String? = nil) throws {
        let manager = FileManager.default
        try? manager.removeItem(at: releaseFolder)
        try? manager.removeItem(at: image)
        try manager.createDirectory(at: releaseFolder, withIntermediateDirectories: true)
        try manager.createDirectory(at: image, withIntermediateDirectories: true)
        let dmg = "Mooring-\(version).dmg"
        let bytes = Data((0..<4000).map { UInt8(truncatingIfNeeded: $0 &* 7 &+ version.count) })
        try bytes.write(to: releaseFolder.appending(path: dmg))
        let hex = sum ?? SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
        try Data("\(hex)  \(dmg)\n".utf8).write(to: releaseFolder.appending(path: dmg + ".sha256"))
        try Self.makeApp(
            at: image.appending(path: "Mooring.app"), version: appVersion ?? version, id: id,
            payload: "the new app \(version)"
        )
        try FileManager.default.createSymbolicLink(
            at: image.appending(path: "Applications"), withDestinationURL: URL(fileURLWithPath: "/Applications")
        )
        try answer("view.json", """
            {"assets":[{"name":"\(dmg)","size":\(bytes.count),"contentType":"application/x-apple-diskimage"},\
            {"name":"\(dmg).sha256","size":\(66 + dmg.count + 1)}],\
            "isDraft":false,"isPrerelease":false,"tagName":"v\(version)"}
            """)
    }

    func answer(_ name: String, _ text: String) throws {
        try Data(text.utf8).write(to: answers.appending(path: name))
    }

    func calls() -> [String] {
        let text = (try? String(contentsOf: root.file("calls.log"), encoding: .utf8)) ?? ""
        return text.split(separator: "\n").map(String.init)
    }

    func text(_ name: String) -> String? {
        try? String(contentsOf: root.file(name), encoding: .utf8)
    }

    /// The `.Mooring-update-*` entries beside the app.
    func staged() -> [URL] {
        let names = (try? FileManager.default.contentsOfDirectory(atPath: apps.path)) ?? []
        return names.filter { $0.hasPrefix(".Mooring-update-") }.sorted().map { apps.appending(path: $0) }
    }

    /// The `update-*` folders in the cache.
    func downloads() -> [String] {
        ((try? FileManager.default.contentsOfDirectory(atPath: cache.path)) ?? []).filter { $0.hasPrefix("update-") }
    }

    /// Every path, mode and content under the app's bundle, as one digest.
    func bundleDigest() -> String {
        Self.digest(of: bundle)
    }

    static func digest(of folder: URL) -> String {
        let manager = FileManager.default
        var hasher = SHA256()
        let paths = (manager.subpaths(atPath: folder.path) ?? []).sorted()
        for path in paths {
            let url = folder.appending(path: path)
            let mode = (try? manager.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int) ?? -1
            hasher.update(data: Data("\(path)|\(mode)|".utf8))
            if let data = manager.contents(atPath: url.path) { hasher.update(data: data) }
        }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    static func makeApp(at url: URL, version: String, id: String, payload: String) throws {
        let contents = url.appending(path: "Contents", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(
            at: contents.appending(path: "MacOS"), withIntermediateDirectories: true
        )
        let plist: [String: Any] = ["CFBundleShortVersionString": version, "CFBundleIdentifier": id]
        let data = try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
        try data.write(to: contents.appending(path: "Info.plist"))
        try Data(payload.utf8).write(to: contents.appending(path: "MacOS/Mooring"))
    }

    private func script(_ name: String, _ body: String) throws {
        let text = """
            #!/bin/sh
            DIR='\(root.url.path)'
            APPS='\(apps.path)'
            A="$DIR/answers"
            printf '%s|' \(name) "$@" >> "$DIR/calls.log"
            echo >> "$DIR/calls.log"
            env > "$DIR/env-\(name).log"
            \(body)

            """
        let url = bin.appending(path: name)
        try Data(text.utf8).write(to: url)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: url.path)
    }

    /// `release view` answers `view.json` / `view.err` / `view.exit`. `release download` copies the
    /// release into `-D`, after noting how many staged copies sat beside the app; with
    /// `download.wait` it first writes the DMG's first 1000 bytes and waits for `go`.
    private static let gh = """
        case "$1 $2" in
        "release view")
          [ -f "$A/view.err" ] && cat "$A/view.err" >&2
          [ -f "$A/view.exit" ] && exit "$(cat "$A/view.exit")"
          cat "$A/view.json"
          exit 0 ;;
        "release download")
          TAG=$3
          while [ $# -gt 0 ]; do [ "$1" = -D ] && OUT=$2; shift; done
          ls -a "$APPS" | grep -c '^\\.Mooring-update-' > "$DIR/staged-at-download.txt"
          if [ -f "$A/download.wait" ]; then
            for f in "$DIR/published/"*.dmg; do head -c 1000 "$f" > "$OUT/$(basename "$f")"; done
            n=0; while [ ! -f "$DIR/go" ] && [ $n -lt 200 ]; do sleep 0.05; n=$((n+1)); done
          fi
          [ -f "$A/download.err" ] && cat "$A/download.err" >&2
          [ -f "$A/download.exit" ] && exit "$(cat "$A/download.exit")"
          cp "$DIR/published/"* "$OUT/"
          exit 0 ;;
        esac
        exit 9
        """

    /// Accepted as notarized unless `spctl-open.*` / `spctl-exec.*` say otherwise; with
    /// `spctl-exec-staged` only the staged copy is rejected. Everything goes to stderr, as the real
    /// one writes it.
    private static let spctl = """
        KIND=exec; case " $* " in *" -t open "*) KIND=open ;; esac
        for a; do LAST=$a; done
        if [ -f "$A/spctl-$KIND-staged" ]; then
          case "$(basename "$LAST")" in
          .Mooring-update-*) printf '%s: rejected\\nsource=no usable signature\\n' "$LAST" >&2; exit 3 ;;
          esac
        fi
        if [ -f "$A/spctl-$KIND.err" ]; then
          cat "$A/spctl-$KIND.err" >&2
          exit "$(cat "$A/spctl-$KIND.exit" 2>/dev/null || echo 3)"
        fi
        printf '%s: accepted\\nsource=Notarized Developer ID\\norigin=Developer ID Application: Someone (S5W3985ZD8)\\n' "$LAST" >&2
        exit 0
        """

    /// `attach` copies `image/` to `<-mountrandom dir>/dmg.AbCdEf` and prints the plist; `detach`
    /// removes the mount (with `detach.mkdir`, it first makes that folder). Both warn on stderr while they succeed, as on macOS 27.
    private static let hdiutil = """
        case "$1" in
        attach)
          echo "hdiutil: WARNING: 'hdiutil attach -nobrowse -readonly ...' is deprecated." >&2
          [ -f "$A/attach.exit" ] && exit "$(cat "$A/attach.exit")"
          while [ $# -gt 0 ]; do [ "$1" = -mountrandom ] && R=$2; shift; done
          M="$R/\(mountName)"
          mkdir -p "$M" && cp -R "$DIR/image/." "$M/"
          cat <<EOF
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0"><dict><key>system-entities</key><array>
        <dict><key>content-hint</key><string>GUID_partition_scheme</string><key>dev-entry</key><string>/dev/disk9</string></dict>
        <dict><key>dev-entry</key><string>/dev/disk10s1</string><key>mount-point</key><string>$M</string><key>volume-kind</key><string>apfs</string></dict>
        </array></dict></plist>
        EOF
          exit 0 ;;
        detach)
          echo "hdiutil: WARNING: 'hdiutil detach ...' is deprecated." >&2
          [ -f "$A/detach.mkdir" ] && mkdir -p "$(cat "$A/detach.mkdir")"
          rm -rf "$2"
          echo '"disk9" ejected.'
          exit 0 ;;
        esac
        exit 9
        """

    /// A copy of the bundle; `ditto.exit` fails it after a partial copy.
    private static let ditto = """
        if [ -f "$A/ditto.exit" ]; then
          mkdir -p "$2/Contents"
          echo "ditto: $2: Permission denied" >&2
          exit "$(cat "$A/ditto.exit")"
        fi
        cp -R "$1" "$2"
        """
}

/// A code checker that answers from a closure and records every path it is asked about.
final class FakeCodeChecker: CodeChecking, @unchecked Sendable {
    private let lock = NSLock()
    private var asked: [(URL, String)] = []
    private var answer: @Sendable (URL) -> CodeCheckResult

    init(_ answer: @escaping @Sendable (URL) -> CodeCheckResult = { _ in .pass }) {
        self.answer = answer
    }

    func set(_ answer: @escaping @Sendable (URL) -> CodeCheckResult) {
        lock.withLock { self.answer = answer }
    }

    var checked: [(url: URL, requirement: String)] { lock.withLock { asked.map { ($0.0, $0.1) } } }

    func check(_ url: URL, requirement: String) -> CodeCheckResult {
        lock.withLock {
            asked.append((url, requirement))
            return answer(url)
        }
    }
}

/// One ordered list of what the swap, the relaunch, the notice and terminate were asked to do.
@MainActor
final class UpdateEvents {
    var lines: [String] = []
}

/// Swaps for real (temp bundles only) and records the relaunch instead of spawning it.
@MainActor
struct RecordingFinisher: UpdateFinishing {
    let events: UpdateEvents

    func swap(_ staged: URL, with current: URL) throws {
        events.lines.append("swap \(staged.lastPathComponent) \(current.lastPathComponent)")
        try BundleSwap.swap(staged, with: current)
    }

    func relaunch(pid: Int32, bundle: URL) throws {
        events.lines.append("relaunch \(pid) \(bundle.lastPathComponent)")
    }
}

@MainActor
final class RecordingNotice: RelaunchNoticing {
    let events: UpdateEvents
    init(events: UpdateEvents) { self.events = events }

    func schedule(version: SemVer) async {
        events.lines.append("notice \(version)")
    }

    func clear() {
        events.lines.append("clear notice")
    }
}
