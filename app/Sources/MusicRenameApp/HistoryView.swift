import MusicRenameCore
import SwiftUI

struct HistoryView: View {
    let model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var chosen: HistoryEntry?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(L.History.title).font(.title2.bold()).padding(16)
            Divider()
            content.frame(maxWidth: .infinity, maxHeight: .infinity)
            Divider()
            HStack {
                Spacer()
                Button(L.History.close) { dismiss() }.keyboardShortcut(.cancelAction)
            }
            .controlSize(.large)
            .padding(16)
        }
        .frame(width: 560, height: 420)
        .onAppear { model.loadHistory() }
        .confirmationDialog(
            L.History.confirm(chosen?.restorable ?? 0),
            isPresented: Binding(get: { chosen != nil }, set: { if !$0 { chosen = nil } }),
            presenting: chosen
        ) { entry in
            Button(L.History.undo) {
                dismiss()
                model.undo(entry.id)
            }
            Button(L.Review.cancel, role: .cancel) {}
        }
    }

    @ViewBuilder private var content: some View {
        if model.historyLoading {
            ProgressView(L.History.loading)
        } else if let problem = model.historyProblem {
            VStack(spacing: 8) {
                Text(L.Trouble.title(problem)).font(.headline)
                Text(L.Trouble.body(problem)).foregroundStyle(.secondary)
                Button(L.Trouble.retry) { model.loadHistory() }
            }
            .multilineTextAlignment(.center)
            .padding(32)
        } else if model.history.isEmpty {
            Text(L.History.empty).foregroundStyle(.secondary)
        } else {
            List(model.history) { entry in row(entry) }
        }
    }

    private func row(_ entry: HistoryEntry) -> some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 8) {
                    Text(date(entry)).fontWeight(.medium)
                    Text(L.History.tracks(entry.tracks)).foregroundStyle(.secondary)
                    if entry.isUndo {
                        Text(L.History.undoRecord).font(.caption).foregroundStyle(.secondary)
                    }
                }
                Text(entry.samples.map { "\($0.old) → \($0.new)" }.joined(separator: "、"))
                    .font(.callout).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer()
            if entry.restorable > 0 {
                Button(L.History.undo) { chosen = entry }
            }
        }
        .padding(.vertical, 6)
    }

    private func date(_ entry: HistoryEntry) -> String {
        entry.localDate?.formatted(
            .dateTime.year().month().day().hour().minute().locale(Locale(identifier: "ja_JP")))
            ?? entry.date
    }
}
