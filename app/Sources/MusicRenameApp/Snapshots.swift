#if DEBUG
    import AppKit
    import MusicRenameCore
    import SwiftUI

    /// `--demo <folder> --snapshots <folder>`: draws each screen off screen, light and dark, and quits.
    @MainActor
    enum Snapshots {
        private static let size = NSSize(width: 920, height: 640)

        static func runIfAsked(_ model: AppModel) {
            let args = CommandLine.arguments
            guard let i = args.firstIndex(of: "--snapshots"), args.indices.contains(i + 1) else { return }
            let folder = URL(fileURLWithPath: args[i + 1])
            Task {
                await take("1-start", RootView(model: model), folder)
                model.scan()
                await wait { model.progress?.phase == .artists && model.remaining != nil }
                await take("2-scanning", RootView(model: model), folder)
                await wait { model.screen == .review }
                for group in RowGroup.allCases {
                    model.group = group
                    await take("3-review-\(group.rawValue)", RootView(model: model), folder)
                }
                await take("4-history", HistoryView(model: model), folder)
                model.apply()
                await wait { if case .finished = model.screen { true } else { false } }
                await take("5-finished", RootView(model: model), folder)
                await take(
                    "6-permission", ProblemView(model: model, problem: .permissionDenied), folder)
                await take(
                    "7-music-closed", ProblemView(model: model, problem: .musicNotRunning), folder)
                await take(
                    "8-failed", ProblemView(model: model, problem: .failed(detail: "x")), folder)
                NSApp.terminate(nil)
            }
        }

        private static func wait(_ done: () -> Bool) async {
            while !done() { try? await Task.sleep(for: .milliseconds(20)) }
        }

        private static func take(_ name: String, _ view: some View, _ folder: URL) async {
            for (suffix, look) in [("light", NSAppearance.Name.aqua), ("dark", .darkAqua)] {
                let window = NSWindow(
                    contentRect: NSRect(origin: .zero, size: size), styleMask: [.titled],
                    backing: .buffered, defer: false)
                window.appearance = NSAppearance(named: look)
                window.contentView = NSHostingView(rootView: view)
                window.setContentSize(size)
                try? await Task.sleep(for: .milliseconds(400))
                guard let content = window.contentView?.superview,
                    let rep = content.bitmapImageRepForCachingDisplay(in: content.bounds)
                else { continue }
                content.cacheDisplay(in: content.bounds, to: rep)
                try? rep.representation(using: .png, properties: [:])?
                    .write(to: folder.appendingPathComponent("\(name)-\(suffix).png"))
            }
        }
    }
#endif
