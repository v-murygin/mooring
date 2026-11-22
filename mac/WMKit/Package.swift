// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "WMKit",
    platforms: [.macOS(.v15)],
    products: [
        .library(name: "WMKit", targets: ["WMKit"]),
    ],
    targets: [
        .target(name: "WMKit"),
        .testTarget(name: "WMKitTests", dependencies: ["WMKit"]),
    ]
)
