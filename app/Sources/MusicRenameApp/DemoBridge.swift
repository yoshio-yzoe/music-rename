#if DEBUG
    import Foundation
    import MusicRenameCore

    /// `--demo <folder>`: replays app/fixtures-style files, to look at the UI without touching Music.
    struct DemoBridge: BridgeRunning {
        let folder: URL

        static func fromArguments() -> DemoBridge? {
            let args = CommandLine.arguments
            guard let i = args.firstIndex(of: "--demo"), args.indices.contains(i + 1) else { return nil }
            return DemoBridge(folder: URL(fileURLWithPath: args[i + 1]))
        }

        func run(_ command: BridgeCommand) -> AsyncThrowingStream<BridgeMessage, Error> {
            let name: String
            switch command {
            case .plan: name = "plan"
            case .preview: name = "preview"
            case .apply, .undo: name = "apply"
            case .history: name = "history"
            }
            let file = folder.appendingPathComponent("\(name).jsonl")
            return AsyncThrowingStream { c in
                let task = Task {
                    do {
                        for line in try Data(contentsOf: file).split(separator: UInt8(ascii: "\n")) {
                            let message = try BridgeMessage.decode(Data(line))
                            if case .progress = message { try await Task.sleep(for: .milliseconds(500)) }
                            c.yield(message)
                        }
                        c.finish()
                    } catch { c.finish(throwing: error) }
                }
                c.onTermination = { _ in task.cancel() }
            }
        }
    }
#endif
