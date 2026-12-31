import MusicRenameCore
import SwiftUI

struct ReviewView: View {
    @Bindable var model: AppModel

    var body: some View {
        if model.rows.isEmpty {
            Page {
                Text(L.Review.nothing).font(.title.bold())
                Button(L.Review.back) { model.backToStart() }.controlSize(.large)
            }
        } else {
            VStack(spacing: 0) {
                header
                table
                Divider()
                footer
            }
            .confirmationDialog(
                model.pendingPreview.map(L.Review.confirmTitle) ?? "",
                isPresented: previewShown(where: { $0.changes > 0 })
            ) {
                Button(L.Review.confirm) { model.apply() }
                Button(L.Review.cancel, role: .cancel) {}
            } message: {
                Text(L.Review.confirmBody)
            }
            .alert(
                L.Review.nothingToChange, isPresented: previewShown(where: { $0.changes == 0 })
            ) {
                Button(L.Review.ok) {}
            } message: {
                Text(L.Review.nothingToChangeBody)
            }
        }
    }

    private func previewShown(where matches: @escaping (ApplyPreview) -> Bool) -> Binding<Bool> {
        Binding(
            get: { model.pendingPreview.map(matches) ?? false },
            set: { if !$0 { model.dismissPreview() } })
    }

    private var header: some View {
        HStack(spacing: 16) {
            Picker("", selection: $model.group) {
                ForEach(RowGroup.allCases, id: \.self) { g in
                    Text("\(L.Review.group(g)) \(model.count(in: g))").tag(g)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .fixedSize()
            Spacer()
            TextField(L.Review.search, text: $model.searchText)
                .textFieldStyle(.roundedBorder)
                .frame(maxWidth: 220)
        }
        .padding(16)
    }

    private var table: some View {
        Table(of: Row.self) {
            if model.group != .japanese {
                TableColumn("") { row in
                    Toggle("", isOn: checked(row))
                        .labelsHidden()
                        .disabled(!row.canApply)
                        .accessibilityLabel("\(row.original)を直す")
                }
                .width(24)
            }

            TableColumn(L.Review.original) { row in
                VStack(alignment: .leading, spacing: 1) {
                    Text(row.original).lineLimit(1).help(row.original)
                    if !context(row).isEmpty {
                        Text(context(row)).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    }
                }
                .padding(.vertical, 3)
            }
            .width(min: 180, ideal: 290)

            if model.group != .japanese {
                TableColumn(L.Review.proposed) { row in
                    HStack(spacing: 6) {
                        TextField(L.Review.placeholder, text: proposed(row))
                            .textFieldStyle(.roundedBorder)
                            .help(row.proposed)
                            .accessibilityLabel("\(row.original)の直したあとの表記")
                        catalogLink(row).frame(width: 14)
                    }
                }
                .width(min: 200, ideal: 330)
            }

            TableColumn(L.Review.tracks) { row in
                Text("\(row.tracks)").monospacedDigit().foregroundStyle(.secondary)
            }
            .width(44)

            // Everything in the first group has the same reason: it matched.
            if model.group != .ready {
                TableColumn(L.Review.reason) { row in
                    Text(L.Review.reason(row.reason)).foregroundStyle(.secondary).lineLimit(1)
                }
                .width(min: 110, ideal: 130)
            }

            if model.group == .japanese {
                TableColumn("") { row in
                    Button(L.Review.include) { model.include(id: row.id) }
                        .buttonStyle(.bordered)
                        .accessibilityLabel("\(row.original)を直す")
                }
                .width(56)
            }
        } rows: {
            ForEach(Row.Kind.allCases, id: \.self) { kind in
                let rows = model.visibleRows.filter { $0.kind == kind }
                if !rows.isEmpty {
                    Section(L.Review.section(kind, rows.count)) { ForEach(rows) { TableRow($0) } }
                }
            }
        }
        // The groups have different columns; a new table spreads them over the full width.
        .id(model.group)
        .alternatingRowBackgrounds(.disabled)
        .overlay {
            if model.visibleRows.isEmpty {
                Text(model.searchText.isEmpty ? L.Review.noRows : L.Review.noMatch)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private var footer: some View {
        HStack {
            Button(L.Review.back) { model.backToStart() }
            Spacer()
            if model.isPreparing { ProgressView().controlSize(.small) }
            if model.group != .japanese {
                Button(model.allVisibleChecked ? L.Review.uncheckAll : L.Review.checkAll) {
                    model.setAllVisible(checked: !model.allVisibleChecked)
                }
                .disabled(!model.visibleRows.contains(where: \.canApply))
            }
            Button(L.Review.apply(model.checkedCount)) { model.prepareApply() }
                .buttonStyle(.borderedProminent)
                .disabled(model.checkedCount == 0)
        }
        .controlSize(.large)
        .disabled(model.isPreparing)
        .padding(16)
    }

    @ViewBuilder private func catalogLink(_ row: Row) -> some View {
        if let url = row.urls.first.flatMap(URL.init(string:)), url.scheme == "https" {
            Link(destination: url) { Image(systemName: "arrow.up.forward.square") }
                .foregroundStyle(.secondary)
                .help(L.Review.open)
                .accessibilityLabel("\(row.original)、\(L.Review.open)")
        } else {
            Color.clear.frame(height: 1)
        }
    }

    /// Where the name appears, unless that only repeats the name.
    private func context(_ row: Row) -> String {
        row.kind == .artist
            ? row.albums.filter { $0 != row.original }.joined(separator: "、") : row.artist
    }

    private func checked(_ row: Row) -> Binding<Bool> {
        Binding(get: { row.checked }, set: { model.setChecked($0, id: row.id) })
    }

    private func proposed(_ row: Row) -> Binding<String> {
        Binding(get: { row.proposed }, set: { model.setProposed($0, id: row.id) })
    }
}
