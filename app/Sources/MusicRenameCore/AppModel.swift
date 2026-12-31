import Foundation
import Observation

/// What the model needs from macOS; replaced in tests.
@MainActor
public protocol SystemActions {
    func openMusic() async
    func openAutomationSettings()
    func keepAwake() -> NSObjectProtocol
    func allowSleep(_ token: NSObjectProtocol)
}

@MainActor
@Observable
public final class AppModel {
    public enum Screen: Equatable {
        case start
        case scanning
        case review
        case writing
        case finished(RunResult, undone: Bool)
        case problem(Problem)
    }

    /// What to run again from the problem screen.
    private enum Retry { case scan, apply, undo(String) }

    public private(set) var screen: Screen = .start
    public private(set) var progress: StepProgress?
    public private(set) var remaining: TimeInterval?
    public private(set) var rows: [Row] = []
    public private(set) var pendingPreview: ApplyPreview?
    public private(set) var isPreparing = false
    public private(set) var history: [HistoryEntry] = []
    public private(set) var historyLoading = false
    public private(set) var historyProblem: Problem?

    public var includeTitles = true
    public var group: RowGroup = .ready
    public var searchText = ""

    @ObservationIgnored private let bridge: BridgeRunning
    @ObservationIgnored private let system: SystemActions
    @ObservationIgnored private var task: Task<Void, Never>?
    @ObservationIgnored private var estimate = RemainingTime()
    @ObservationIgnored private var retry = Retry.scan

    public init(bridge: BridgeRunning, system: SystemActions) {
        self.bridge = bridge
        self.system = system
    }

    // MARK: derived

    public var isBusy: Bool { screen == .scanning || screen == .writing || isPreparing || historyLoading }
    public var isWriting: Bool { screen == .writing }
    public var checkedCount: Int { rows.lazy.filter(\.checked).count }

    public var visibleRows: [Row] {
        let query = searchText.trimmingCharacters(in: .whitespaces)
        return rows.filter { row in
            guard row.group == group else { return false }
            return query.isEmpty
                || [row.original, row.proposed, row.artist].contains {
                    $0.localizedStandardContains(query)
                }
        }
    }

    /// Every row on screen that can be checked is checked.
    public var allVisibleChecked: Bool {
        let usable = visibleRows.filter(\.canApply)
        return !usable.isEmpty && usable.allSatisfy(\.checked)
    }

    public func count(in group: RowGroup) -> Int { rows.lazy.filter { $0.group == group }.count }

    // MARK: editing

    public func setChecked(_ checked: Bool, id: Row.ID) {
        guard let i = rows.firstIndex(where: { $0.id == id }) else { return }
        rows[i].checked = checked && rows[i].canApply
    }

    public func setProposed(_ value: String, id: Row.ID) {
        guard let i = rows.firstIndex(where: { $0.id == id }), rows[i].proposed != value else { return }
        rows[i].proposed = value
        if !rows[i].canApply { rows[i].checked = false }
    }

    /// Takes a row out of "leave as is": to be renamed, or to be given an English name first.
    public func include(id: Row.ID) {
        guard let i = rows.firstIndex(where: { $0.id == id }), rows[i].group == .japanese else { return }
        rows[i].checked = rows[i].canApply
        rows[i].group = rows[i].canApply ? .ready : .check
    }

    public func setAllVisible(checked: Bool) {
        let ids = Set(visibleRows.map(\.id))
        for i in rows.indices where ids.contains(rows[i].id) {
            rows[i].checked = checked && rows[i].canApply
        }
    }

    // MARK: actions

    public func scan() {
        retry = .scan
        rows = []
        searchText = ""
        group = .ready
        start(.scanning) { [self] in
            var found: [Row] = []
            for try await message in bridge.run(.plan(titles: includeTitles)) {
                switch message {
                case .progress(let p): show(p)
                case .row(let row): found.append(row)
                default: break
                }
            }
            try Task.checkCancellation()
            rows = found
            if count(in: .ready) == 0, count(in: .check) > 0 { group = .check }
            screen = .review
        }
    }

    public func cancelScan() {
        guard screen == .scanning else { return }
        task?.cancel()
        screen = .start
    }

    /// Counts what would change; the view then asks for confirmation.
    public func prepareApply() {
        guard !isBusy, checkedCount > 0 else { return }
        retry = .apply
        isPreparing = true
        task = Task {
            defer { isPreparing = false }
            do {
                for try await message in bridge.run(.preview(rows)) {
                    if case .preview(let p) = message { pendingPreview = p }
                }
            } catch {
                screen = .problem(asProblem(error))
            }
        }
    }

    public func dismissPreview() { pendingPreview = nil }

    public func apply() {
        pendingPreview = nil
        retry = .apply
        write(.apply(rows), undone: false)
    }

    public func undo(_ id: HistoryEntry.ID) {
        retry = .undo(id)
        write(.undo(id), undone: true)
    }

    public func loadHistory() {
        guard !historyLoading else { return }
        historyLoading = true
        historyProblem = nil
        Task {
            defer { historyLoading = false }
            do {
                var entries: [HistoryEntry] = []
                for try await message in bridge.run(.history) {
                    if case .history(let entry) = message { entries.append(entry) }
                }
                history = entries
            } catch {
                historyProblem = asProblem(error)
            }
        }
    }

    public func backToStart() {
        guard !isBusy else { return }
        rows = []
        screen = .start
    }

    public func backToReview() {
        guard !isBusy, !rows.isEmpty else { return backToStart() }
        screen = .review
    }

    public var canReturnToReview: Bool {
        if case .apply = retry { return !rows.isEmpty }
        return false
    }

    public func tryAgain() {
        switch retry {
        case .scan: scan()
        // Never write straight from an error screen: go back and confirm again.
        case .apply: backToReview()
        case .undo(let id): undo(id)
        }
    }

    public func openMusicAndTryAgain() {
        Task {
            await system.openMusic()
            tryAgain()
        }
    }

    public func openAutomationSettings() { system.openAutomationSettings() }

    // MARK: running

    private func write(_ command: BridgeCommand, undone: Bool) {
        start(.writing) { [self] in
            var result: RunResult?
            for try await message in bridge.run(command) {
                switch message {
                case .progress(let p): show(p)
                case .result(let r): result = r
                default: break
                }
            }
            guard let result else { throw Problem.failed(detail: "no result") }
            screen = .finished(result, undone: undone)
        }
    }

    private func start(_ next: Screen, _ work: @escaping @MainActor () async throws -> Void) {
        guard !isBusy else { return }
        screen = next
        progress = nil
        remaining = nil
        estimate = RemainingTime()
        task = Task {
            let awake = system.keepAwake()
            defer { system.allowSleep(awake) }
            do {
                try await work()
            } catch {
                // After "stop" the user is already back at the start (or in a new scan).
                if Task.isCancelled { return }
                let problem = asProblem(error)
                screen = problem == .cancelled ? .start : .problem(problem)
            }
        }
    }

    private func show(_ p: StepProgress) {
        guard !Task.isCancelled else { return }
        progress = p
        remaining = estimate.update(p)
    }

    private func asProblem(_ error: Error) -> Problem {
        if error is CancellationError { return .cancelled }
        return error as? Problem ?? .failed(detail: error.localizedDescription)
    }
}
