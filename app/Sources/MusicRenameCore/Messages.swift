import Foundation

/// Must equal `PROTOCOL` in `music_rename/bridge.py`.
public let supportedProtocol = 1

public enum RowGroup: String, Codable, CaseIterable, Sendable {
    case ready, check, japanese
}

public struct Row: Codable, Identifiable, Equatable, Sendable {
    public enum Kind: String, Codable, CaseIterable, Sendable { case artist, album, song }

    public let id: String
    public let kind: Kind
    public let original: String
    public var proposed: String
    /// The artist name the song/album rows were looked up under. Sent back untouched.
    public let planned: String
    public let fields: [String]
    public let artist: String
    public var group: RowGroup
    public let reason: String
    public var checked: Bool
    public let tracks: Int
    public let albums: [String]
    public let urls: [String]

    public var canApply: Bool {
        let value = proposed.trimmingCharacters(in: .whitespacesAndNewlines)
        return !value.isEmpty && value != original
    }
}

public struct StepProgress: Codable, Equatable, Sendable {
    public enum Phase: String, Codable, Sendable { case reading, artists, titles, writing }

    public let phase: Phase
    public let index: Int
    public let total: Int
    public let name: String

    public init(phase: Phase, index: Int, total: Int, name: String) {
        self.phase = phase
        self.index = index
        self.total = total
        self.name = name
    }
}

public struct ApplyPreview: Codable, Equatable, Sendable {
    public let tracks: Int
    public let changes: Int
}

public struct RunResult: Codable, Equatable, Sendable {
    public struct Failure: Codable, Equatable, Hashable, Sendable {
        public let old: String
        public let new: String
        public let code: String
    }

    public let tracks: Int
    public let changes: Int
    public let failed: Int
    public let kept: Int
    public let backup: String
    public let failures: [Failure]
}

public struct HistoryEntry: Codable, Identifiable, Equatable, Sendable {
    public struct Sample: Codable, Equatable, Hashable, Sendable {
        public let old: String
        public let new: String
    }

    public let id: String
    public let date: String
    public let tracks: Int
    public let restorable: Int
    public let isUndo: Bool
    public let samples: [Sample]

    enum CodingKeys: String, CodingKey {
        case id, date, tracks, restorable, samples
        case isUndo = "is_undo"
    }

    /// The bridge sends local time without a zone.
    public var localDate: Date? {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return f.date(from: date)
    }
}

public enum BridgeMessage: Equatable, Sendable {
    case hello(protocolVersion: Int)
    case progress(StepProgress)
    case row(Row)
    case preview(ApplyPreview)
    case result(RunResult)
    case history(HistoryEntry)
    case done
    case error(code: String, detail: String)
    /// A type this version does not know: ignored.
    case unknown

    private struct Head: Decodable {
        let type: String
        let `protocol`: Int?
        let code: String?
        let detail: String?
    }

    public static func decode(_ line: Data) throws -> BridgeMessage {
        let decoder = JSONDecoder()
        let head = try decoder.decode(Head.self, from: line)
        switch head.type {
        case "hello": return .hello(protocolVersion: head.protocol ?? 0)
        case "progress": return .progress(try decoder.decode(StepProgress.self, from: line))
        case "row": return .row(try decoder.decode(Row.self, from: line))
        case "preview": return .preview(try decoder.decode(ApplyPreview.self, from: line))
        case "result": return .result(try decoder.decode(RunResult.self, from: line))
        case "history": return .history(try decoder.decode(HistoryEntry.self, from: line))
        case "done": return .done
        case "error": return .error(code: head.code ?? "", detail: head.detail ?? "")
        default: return .unknown
        }
    }
}
