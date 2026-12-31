import MusicRenameCore
import SwiftUI

struct RootView: View {
    @Bindable var model: AppModel
    @State private var showHistory = false

    var body: some View {
        Group {
            switch model.screen {
            case .start: StartView(model: model)
            case .scanning: ScanView(model: model)
            case .review: ReviewView(model: model)
            case .writing: WritingView(model: model)
            case .finished(let result, let undone):
                FinishedView(model: model, result: result, undone: undone)
            case .problem(let problem): ProblemView(model: model, problem: problem)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button(L.History.title, systemImage: "clock.arrow.circlepath") { showHistory = true }
                    .labelStyle(.titleAndIcon)
                    .disabled(model.isBusy)
            }
        }
        .sheet(isPresented: $showHistory) { HistoryView(model: model) }
    }
}

/// Centered page used by every screen except the list.
struct Page<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        VStack(spacing: 20) { content }
            .multilineTextAlignment(.center)
            .frame(maxWidth: 480)
            .padding(40)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

struct StartView: View {
    @Bindable var model: AppModel

    var body: some View {
        Page {
            Text(L.Start.title).font(.title.bold())

            Renames(pairs: L.Start.example)

            Toggle(L.Start.titles, isOn: $model.includeTitles)

            Button { model.scan() } label: { Text(L.Start.scan).frame(minWidth: 160) }
                .buttonStyle(.borderedProminent)
                .controlSize(.extraLarge)
                .keyboardShortcut(.defaultAction)
        }
    }
}

/// "Before → after" lines: what this app is about, shown first and again when it is done.
struct Renames: View {
    let pairs: [(String, String)]

    var body: some View {
        Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 8) {
            ForEach(Array(pairs.enumerated()), id: \.offset) { _, pair in
                GridRow {
                    Text(pair.0).foregroundStyle(.secondary).gridColumnAlignment(.trailing)
                    Image(systemName: "arrow.right").foregroundStyle(.tertiary)
                        .accessibilityLabel("から")
                    Text(pair.1).fontWeight(.semibold)
                }
                .lineLimit(1)
            }
        }
        .font(.title3)
        .padding(.vertical, 4)
    }
}

struct ScanView: View {
    let model: AppModel

    var body: some View {
        Page {
            Text(L.Scan.title).font(.title.bold())
            ProgressBlock(progress: model.progress)
            Text(status).foregroundStyle(.secondary).monospacedDigit()
            Text(L.Scan.note).font(.callout).foregroundStyle(.secondary)
            Button(L.Scan.stop, role: .cancel) { model.cancelScan() }
                .controlSize(.large)
                .keyboardShortcut(.cancelAction)
        }
    }

    private var status: String {
        guard let p = model.progress, p.phase != .reading else { return " " }
        return model.remaining.map(L.Scan.remaining) ?? L.Scan.estimating
    }
}

struct WritingView: View {
    let model: AppModel

    var body: some View {
        Page {
            Text(L.Writing.title).font(.title.bold())
            ProgressBlock(progress: model.progress)
            Text(model.remaining.map(L.Scan.remaining) ?? L.Scan.estimating)
                .foregroundStyle(.secondary).monospacedDigit()
            Text(L.Writing.note).foregroundStyle(.secondary)
        }
    }
}

private struct ProgressBlock: View {
    let progress: StepProgress?

    var body: some View {
        VStack(spacing: 8) {
            if let p = progress, p.total > 0 {
                // "3 of 10" means the third is still being worked on, except when writing.
                let done = p.phase == .writing ? p.index : p.index - 1
                ProgressView(value: Double(done), total: Double(p.total))
                HStack {
                    Text(L.Scan.phase(p.phase))
                    Spacer()
                    Text("\(p.index) / \(p.total)").monospacedDigit()
                }
                .foregroundStyle(.secondary)
                Text(p.name.isEmpty ? " " : p.name).font(.title3).lineLimit(1).truncationMode(.middle)
            } else {
                ProgressView().progressViewStyle(.linear)
                Text(L.Scan.phase(nil)).foregroundStyle(.secondary)
            }
        }
    }
}

struct FinishedView: View {
    let model: AppModel
    let result: RunResult
    let undone: Bool
    private static let exampleCount = 3

    var body: some View {
        Page {
            Text(L.Finished.title(result, undone: undone)).font(.title.bold())
            if !undone {
                Renames(pairs: examples)
                Text(L.Finished.body).foregroundStyle(.secondary)
            }
            if result.kept > 0 { Text(L.Finished.kept(result.kept)) }
            if result.failed > 0 { failures }
            HStack {
                if !undone, !result.backup.isEmpty {
                    Button(L.Finished.undo) { model.undo(result.backup) }
                }
                Button(L.Finished.done) { model.backToStart() }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
            }
            .controlSize(.large)
        }
    }

    private var examples: [(String, String)] {
        model.rows.filter(\.checked).prefix(Self.exampleCount).map { ($0.original, $0.proposed) }
    }

    private var failures: some View {
        DisclosureGroup(L.Finished.failed(result.failed)) {
            ScrollView {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(result.failures.enumerated()), id: \.offset) { _, f in
                        HStack {
                            Text("\(f.old) → \(f.new)")
                            Spacer()
                            Text(L.Finished.failure(f.code)).foregroundStyle(.secondary)
                        }
                    }
                }
                .font(.callout)
            }
            .frame(maxHeight: 140)
        }
        .multilineTextAlignment(.leading)
    }
}

struct ProblemView: View {
    let model: AppModel
    let problem: Problem
    @State private var copied = false

    var body: some View {
        Page {
            Text(L.Trouble.title(problem)).font(.title.bold())
            Text(L.Trouble.body(problem)).foregroundStyle(.secondary)
            HStack {
                if model.canReturnToReview {
                    Button(L.Trouble.back) { model.backToReview() }
                } else {
                    Button(L.Trouble.back) { model.backToStart() }
                }
                actions
            }
            .controlSize(.large)
        }
    }

    @ViewBuilder private var actions: some View {
        switch problem {
        case .musicNotRunning:
            primary(L.Trouble.openMusic) { model.openMusicAndTryAgain() }
        case .permissionDenied:
            Button(L.Trouble.retry) { model.tryAgain() }
            primary(L.Trouble.openSettings) { model.openAutomationSettings() }
        case .offline:
            primary(L.Trouble.retry) { model.tryAgain() }
        case .cancelled:
            primary(L.Trouble.retry) { model.tryAgain() }
        case .failed(let detail):
            Button(copied ? L.Trouble.copied : L.Trouble.copy) {
                NSPasteboard.general.clearContents()
                copied = NSPasteboard.general.setString(detail, forType: .string)
            }
            primary(L.Trouble.retry) { model.tryAgain() }
        }
    }

    private func primary(_ title: String, _ action: @escaping () -> Void) -> some View {
        Button(title, action: action).buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
    }
}
