import Foundation

public enum BridgeCommand: Equatable, Sendable {
    case plan(titles: Bool)
    case preview([Row])
    case apply([Row])
    case history
    case undo(String)

    var arguments: [String] {
        switch self {
        case .plan(let titles): return titles ? ["plan", "--titles"] : ["plan"]
        case .preview: return ["preview"]
        case .apply: return ["apply"]
        case .history: return ["history"]
        case .undo(let id): return ["undo", id]
        }
    }

    func input() throws -> Data? {
        switch self {
        case .preview(let rows), .apply(let rows): return try JSONEncoder().encode(["rows": rows])
        default: return nil
        }
    }
}

public enum Problem: Error, Equatable, Sendable {
    case musicNotRunning, permissionDenied, offline, cancelled
    case failed(detail: String)

    init(code: String, detail: String) {
        switch code {
        case "music_not_running": self = .musicNotRunning
        case "permission_denied": self = .permissionDenied
        case "offline": self = .offline
        case "cancelled": self = .cancelled
        default: self = .failed(detail: "\(code): \(detail)")
        }
    }
}

/// Runs one command. The stream ends normally only after a final message; cancelling the
/// consuming task stops the command.
public protocol BridgeRunning: Sendable {
    func run(_ command: BridgeCommand) -> AsyncThrowingStream<BridgeMessage, Error>
}

/// Turns raw output lines into messages and checks the conversation is complete.
struct MessageReader {
    private var greeted = false
    private(set) var finished = false

    mutating func read(_ line: Data) throws -> BridgeMessage? {
        let message: BridgeMessage
        do {
            message = try BridgeMessage.decode(line)
        } catch {
            throw Problem.failed(detail: "unreadable output: \(String(decoding: line.prefix(300), as: UTF8.self))")
        }
        if !greeted {
            guard case .hello(supportedProtocol) = message else {
                throw Problem.failed(detail: "protocol mismatch")
            }
            greeted = true
            return nil
        }
        switch message {
        case .error(let code, let detail): throw Problem(code: code, detail: detail)
        case .done, .preview, .result: finished = true
        case .unknown: return nil
        default: break
        }
        return message
    }
}

public struct ProcessBridge: BridgeRunning {
    static let killAfter: TimeInterval = 5
    let python: URL
    let script: URL

    public init(python: URL, script: URL) {
        self.python = python
        self.script = script
    }

    public func run(_ command: BridgeCommand) -> AsyncThrowingStream<BridgeMessage, Error> {
        AsyncThrowingStream { continuation in
            let process = Process()
            process.executableURL = python
            process.arguments = ["-I", "-B", script.path] + command.arguments
            // Nothing from the user's shell: another Python must not leak in.
            process.environment = [
                "PATH": "/usr/bin:/bin", "HOME": NSHomeDirectory(), "TMPDIR": NSTemporaryDirectory(),
            ]
            let output = Pipe(), errors = Pipe(), input = Pipe()
            process.standardOutput = output
            process.standardError = errors
            process.standardInput = input

            continuation.onTermination = { reason in
                guard case .cancelled = reason, process.isRunning else { return }
                process.interrupt()
                DispatchQueue.global().asyncAfter(deadline: .now() + Self.killAfter) {
                    if process.isRunning { kill(process.processIdentifier, SIGKILL) }
                }
            }

            let data: Data?
            do {
                data = try command.input()
                try process.run()
            } catch {
                continuation.finish(throwing: Problem.failed(detail: error.localizedDescription))
                return
            }

            let errorText = ErrorText()
            let drained = DispatchGroup()
            DispatchQueue.global().async(group: drained) {
                errorText.value = errors.fileHandleForReading.readDataToEndOfFile()
            }
            DispatchQueue.global().async {
                // A child that died early closes the pipe: the error shows up when reading.
                if let data { try? input.fileHandleForWriting.write(contentsOf: data) }
                try? input.fileHandleForWriting.close()
            }
            DispatchQueue.global().async {
                var reader = MessageReader()
                var buffer = Data()
                do {
                    while true {
                        let chunk = output.fileHandleForReading.availableData
                        if chunk.isEmpty { break }
                        buffer.append(chunk)
                        while let end = buffer.firstIndex(of: UInt8(ascii: "\n")) {
                            let line = Data(buffer[buffer.startIndex..<end])
                            buffer.removeSubrange(buffer.startIndex...end)
                            if let message = try reader.read(line) { continuation.yield(message) }
                        }
                    }
                    process.waitUntilExit()
                    drained.wait()
                    guard reader.finished else {
                        let text = String(decoding: errorText.value.suffix(2000), as: UTF8.self)
                        throw Problem.failed(detail: "exit \(process.terminationStatus)\n\(text)")
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
        }
    }
}

private final class ErrorText: @unchecked Sendable {
    // Written once before the group is left, read after waiting for the group.
    var value = Data()
}
