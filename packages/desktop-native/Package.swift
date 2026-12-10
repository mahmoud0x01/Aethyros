// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "Aethyros",
    platforms: [.macOS(.v26)],
    dependencies: [
        .package(url: "https://github.com/Jakubantalik/Libraries.dev", branch: "main")
    ],
    targets: [
        .executableTarget(
            name: "Aethyros",
            dependencies: [.product(name: "ThinkingOrbsKit", package: "Libraries.dev")]
        )
    ]
)
