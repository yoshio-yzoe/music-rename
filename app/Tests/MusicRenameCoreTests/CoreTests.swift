import Foundation
import XCTest

@testable import MusicRenameCore

private let fixtures = URL(fileURLWithPath: #filePath)
    .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    .appendingPathComponent("fixtures")

private func messages(_ name: String) throws -> [BridgeMessage] {
    try Data(contentsOf: fixtures.appendingPathComponent("\(name).jsonl"))
        .split(separator: UInt8(ascii: "\n")).map { try BridgeMessage.decode(Data($0)) }
}

/// Replays canned messages; `hang` keeps the stream open until it is cancelled.
private final class FakeBridge: BridgeRunning, @unchecked Sendable {
    var replies: [String: Result<[BridgeMessage], Problem>] = [:]
    var hang = false
    private(set) var commands: [BridgeCommand] = []

    func run(_ command: BridgeCommand) -> AsyncThrowingStream<BridgeMessage, Error> {
        commands.append(command)
        let reply = replies[command.arguments[0]] ?? .success([])
        let hang = self.hang
        return AsyncThrowingStream { c in
            switch reply {
            case .success(let list):
                list.forEach { c.yield($0) }
                if !hang { c.finish() }
            case .failure(let p): c.finish(throwing: p)
            }
        }
    }
}

@MainActor
private final class FakeSystem: SystemActions {
    var awake = 0
    var opened = 0
    func openMusic() async { opened += 1 }
    func openAutomationSettings() {}
    func keepAwake() -> NSObjectProtocol { awake += 1; return NSObject() }
    func allowSleep(_ token: NSObjectProtocol) { awake -= 1 }
}

@MainActor
final class ModelTests: XCTestCase {
    private var bridge = FakeBridge()
    private var system = FakeSystem()
    private var model: AppModel!

    override func setUp() async throws {
        bridge = FakeBridge()
        for name in ["plan", "preview", "apply", "history"] {
            bridge.replies[name] = .success(Array(try messages(name).dropFirst()))
        }
        bridge.replies["undo"] = bridge.replies["apply"]
        system = FakeSystem()
        model = AppModel(bridge: bridge, system: system)
    }

    private func wait(_ what: String = #function, until done: @MainActor () -> Bool) async throws {
        for _ in 0..<400 {
            if done() { return }
            try await Task.sleep(for: .milliseconds(5))
        }
        XCTFail("timed out: \(what)")
    }

    private func scanned() async throws {
        model.scan()
        try await wait { self.model.screen == .review }
    }

    private func row(_ original: String) -> Row { model.rows.first { $0.original == original }! }

    func testScanReviewApply() async throws {  // S3
        try await scanned()
        XCTAssertEqual(model.rows.count, 8)
        XCTAssertEqual(model.checkedCount, 2)
        model.prepareApply()
        try await wait { self.model.pendingPreview != nil && !self.model.isPreparing }
        XCTAssertEqual(model.pendingPreview, ApplyPreview(tracks: 2, changes: 4))
        model.apply()
        try await wait { if case .finished = self.model.screen { true } else { false } }
        XCTAssertNil(model.pendingPreview)
        XCTAssertEqual(bridge.commands.last, .apply(model.rows))
        try await wait { self.system.awake == 0 }
    }

    func testCancelReturnsToStart() async throws {  // S4
        bridge.hang = true
        model.scan()
        try await wait { self.model.progress != nil }
        XCTAssertEqual(system.awake, 1)
        model.cancelScan()
        XCTAssertEqual(model.screen, .start)
        try await wait { self.system.awake == 0 }
        XCTAssertEqual(model.screen, .start)
        XCTAssertTrue(model.rows.isEmpty)
    }

    func testProblems() async throws {  // S5
        for p in [Problem.musicNotRunning, .permissionDenied, .offline, .failed(detail: "x")] {
            bridge.replies["plan"] = .failure(p)
            model.scan()
            try await wait { self.model.screen == .problem(p) }
        }
        bridge.replies["plan"] = .success(Array(try messages("plan").dropFirst()))
        model.openMusicAndTryAgain()
        try await wait { self.model.screen == .review }
        XCTAssertEqual(system.opened, 1)
    }

    func testRetryAfterFailedWriteAsksAgain() async throws {
        try await scanned()
        bridge.replies["apply"] = .failure(.musicNotRunning)
        model.apply()
        try await wait { self.model.screen == .problem(.musicNotRunning) }
        let sent = bridge.commands.count
        model.tryAgain()
        XCTAssertEqual(model.screen, .review)
        XCTAssertEqual(bridge.commands.count, sent)
    }

    func testGroupsAndSearch() async throws {  // S6
        try await scanned()
        XCTAssertEqual(RowGroup.allCases.map { model.count(in: $0) }, [2, 4, 2])
        model.group = .check
        model.searchText = "minot"
        XCTAssertEqual(model.visibleRows.map(\.original), ["ミノタウロス"])
        model.searchText = ""
        XCTAssertFalse(model.allVisibleChecked)
        model.setAllVisible(checked: true)
        XCTAssertTrue(model.allVisibleChecked)
        XCTAssertEqual(model.checkedCount, 4)  // rows without a new value stay unchecked
    }

    func testIncludeMovesARowOutOfLeaveAsIs() async throws {
        try await scanned()
        let named = row("スピッツ"), unnamed = row("アイドル・はなこ")
        XCTAssertTrue(named.canApply)
        XCTAssertFalse(unnamed.canApply)
        model.include(id: named.id)
        model.include(id: unnamed.id)
        XCTAssertEqual([row("スピッツ").group, row("アイドル・はなこ").group], [.ready, .check])
        XCTAssertEqual([row("スピッツ").checked, row("アイドル・はなこ").checked], [true, false])
        XCTAssertEqual(model.count(in: .japanese), 0)
    }

    func testEmptyValueUnchecks() async throws {  // S7
        try await scanned()
        let id = row("テイラー・スウィフト").id
        model.setProposed("  ", id: id)
        XCTAssertFalse(row("テイラー・スウィフト").checked)
        model.setChecked(true, id: id)
        XCTAssertFalse(row("テイラー・スウィフト").checked)
        let unknown = row("ナゾノヒト").id
        model.setProposed("Nazo", id: unknown)
        model.setChecked(true, id: unknown)
        XCTAssertTrue(row("ナゾノヒト").checked)
    }

    func testHistoryAndUndo() async throws {
        model.loadHistory()
        try await wait { !self.model.historyLoading }
        let entry = try XCTUnwrap(model.history.first)
        XCTAssertNotNil(entry.localDate)
        model.undo(entry.id)
        try await wait { if case .finished(_, undone: true) = self.model.screen { true } else { false } }
    }

    func testNoSecondOperationWhileBusy() async throws {
        bridge.hang = true
        model.scan()
        model.scan()
        model.undo("x")
        try await wait { self.model.progress != nil }
        XCTAssertEqual(bridge.commands.count, 1)
        model.cancelScan()
    }
}

final class ProtocolTests: XCTestCase {
    func testFixturesDecode() throws {  // S1
        for name in ["plan", "preview", "apply", "history", "error"] {
            XCTAssertFalse(try messages(name).contains(.unknown), name)
        }
        XCTAssertEqual(try BridgeMessage.decode(Data(#"{"type":"later"}"#.utf8)), .unknown)
    }

    func testVersionMismatch() {  // S2
        var reader = MessageReader()
        XCTAssertThrowsError(try reader.read(Data(#"{"type":"hello","protocol":99}"#.utf8)))
        var silent = MessageReader()
        XCTAssertThrowsError(try silent.read(Data(#"{"type":"done"}"#.utf8)))
    }

    func testRemainingTime() {  // S9
        var r = RemainingTime()
        let t0 = Date(timeIntervalSince1970: 0)
        var last: TimeInterval?
        for i in 1...10 {
            last = r.update(
                StepProgress(phase: .artists, index: i, total: 20, name: ""), at: t0 + Double(i) * 6)
            if i <= RemainingTime.minimumSteps { XCTAssertNil(last) }
        }
        XCTAssertEqual(try XCTUnwrap(last), 66, accuracy: 0.001)
        XCTAssertNil(r.update(StepProgress(phase: .titles, index: 1, total: 5, name: ""), at: t0 + 70))
    }
}

/// Real child processes, with a shell script standing in for Python.
final class ProcessBridgeTests: XCTestCase {
    private func bridge(_ body: String) throws -> ProcessBridge {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
        let exe = dir.appendingPathComponent("python")
        try "#!/bin/sh\n\(body)\n".write(to: exe, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: exe.path)
        return ProcessBridge(python: exe, script: dir.appendingPathComponent("x.py"))
    }

    private let hello = #"echo '{"type":"hello","protocol":1}'"#

    private func collect(_ b: ProcessBridge, _ c: BridgeCommand = .history) async throws -> [BridgeMessage] {
        var out: [BridgeMessage] = []
        for try await m in b.run(c) { out.append(m) }
        return out
    }

    func testReadsToTheEnd() async throws {
        let b = try bridge("\(hello)\ncat >/dev/null\necho '{\"type\":\"done\"}'")
        let result = try await collect(b, .preview([]))
        XCTAssertEqual(result, [.done])
    }

    func testCrashIsReported() async throws {  // S8
        let b = try bridge("\(hello)\necho boom >&2\nexit 3")
        do {
            _ = try await collect(b)
            XCTFail("should throw")
        } catch Problem.failed(let detail) {
            XCTAssertTrue(detail.contains("exit 3") && detail.contains("boom"), detail)
        }
    }

    func testCancelInterruptsTheChild() async throws {
        let flag = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: flag) }
        let b = try bridge(
            "trap 'touch \(flag.path); exit 130' INT\n\(hello)\n"
                + #"echo '{"type":"progress","phase":"reading","index":0,"total":0,"name":""}'"#
                + "\nwhile :; do sleep 0.05; done")
        let task = Task { for try await _ in b.run(.history) {} }
        try await Task.sleep(for: .milliseconds(400))
        task.cancel()
        for _ in 0..<100 where !FileManager.default.fileExists(atPath: flag.path) {
            try await Task.sleep(for: .milliseconds(20))
        }
        XCTAssertTrue(FileManager.default.fileExists(atPath: flag.path))
    }
}
