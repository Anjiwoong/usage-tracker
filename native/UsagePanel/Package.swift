// swift-tools-version:5.10
// 메뉴바 팝오버 패널(SwiftUI). 파이썬 앱이 dylib으로 읽어 NSPopover에 붙인다.
import PackageDescription

let package = Package(
    name: "UsagePanel",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "UsagePanel", type: .dynamic, targets: ["UsagePanel"]),
    ],
    targets: [
        .target(name: "UsagePanel", path: "Sources/UsagePanel"),
    ]
)
