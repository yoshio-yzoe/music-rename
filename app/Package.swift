// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "MusicRename",
    defaultLocalization: "ja",
    platforms: [.macOS("14.4")],
    targets: [
        .target(name: "MusicRenameCore"),
        .executableTarget(name: "MusicRenameApp", dependencies: ["MusicRenameCore"]),
        .testTarget(name: "MusicRenameCoreTests", dependencies: ["MusicRenameCore"]),
    ]
)
