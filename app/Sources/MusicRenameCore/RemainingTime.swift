import Foundation

/// Estimates the time left in one phase from the recent pace.
public struct RemainingTime: Sendable {
    static let minimumSteps = 5
    static let window = 20

    private var phase: StepProgress.Phase?
    private var marks: [(index: Int, time: Date)] = []

    public init() {}

    public mutating func update(_ progress: StepProgress, at time: Date = Date()) -> TimeInterval? {
        if progress.phase != phase {
            phase = progress.phase
            marks = []
        }
        marks.append((progress.index, time))
        if marks.count > Self.window { marks.removeFirst() }
        guard let first = marks.first, marks.count > Self.minimumSteps, progress.index > first.index
        else { return nil }
        let pace = time.timeIntervalSince(first.time) / Double(progress.index - first.index)
        return pace * Double(progress.total - progress.index + 1)
    }
}
