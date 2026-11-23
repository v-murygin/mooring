// swift-tools-version: 6.0
import Foundation
import PackageDescription

// The launcher's code-signing identifier comes from this plist, linked into the binary.
let launcherInfoPlist = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
    .appendingPathComponent("Support/agent-launcher-Info.plist").path

let package = Package(
    name: "WMKit",
    platforms: [.macOS(.v15)],
    products: [
        .library(name: "WMKit", targets: ["WMKit"]),
        .executable(name: "agent-launcher", targets: ["AgentLauncher"]),
    ],
    targets: [
        .target(name: "WMKit"),
        .executableTarget(
            name: "AgentLauncher",
            linkerSettings: [.unsafeFlags([
                "-Xlinker", "-sectcreate", "-Xlinker", "__TEXT", "-Xlinker", "__info_plist",
                "-Xlinker", launcherInfoPlist,
            ])]
        ),
        .testTarget(name: "WMKitTests", dependencies: ["WMKit", "AgentLauncher"]),
    ]
)
