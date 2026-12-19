// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import Charts

/// Dashboard de widgets (kpi, barras, linhas, pizza, tabela). Somente leitura:
/// cada widget executa a consulta no servidor ao abrir.
struct DashboardView: View {
    let folder: String
    @Environment(ServerStore.self) private var servers
    @State private var info: DashboardInfo?
    @State private var error: String?

    var body: some View {
        ScrollView {
            LazyVStack(spacing: 14) {
                if let error { ErrorBanner(message: error) }
                if let info {
                    ForEach(info.widgets) { w in WidgetCard(folder: folder, widget: w) }
                    if info.widgets.isEmpty { Text("Sem widgets").foregroundStyle(Theme.subtleText).padding(.top, 40) }
                } else if error == nil { ProgressView().padding(.top, 40) }
            }
            .padding(16)
        }
        .background(Theme.background)
        .navigationTitle(info?.title ?? (folder as NSString).lastPathComponent)
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        guard let c = servers.client else { return }
        do { info = try await c.dashboard(folder: folder); error = nil } catch { self.error = error.localizedDescription }
    }
}

private struct WidgetCard: View {
    let folder: String
    let widget: DashboardWidget
    @Environment(ServerStore.self) private var servers
    @State private var result: WidgetResult?
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(widget.title).font(.subheadline.weight(.semibold)).foregroundStyle(Theme.inkSecondary)
            if let error { Text(error).font(.footnote).foregroundStyle(Theme.danger) }
            else if let result {
                if let e = result.error { Text(e).font(.footnote).foregroundStyle(Theme.danger) }
                else { content(result) }
            } else { ProgressView().frame(maxWidth: .infinity, minHeight: 80) }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 14).fill(Theme.panel))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.border))
        .task {
            guard let c = servers.client else { return }
            do { result = try await c.executeWidget(folder: folder, id: widget.id) } catch { self.error = error.localizedDescription }
        }
    }

    private static let palette: [Color] = [Theme.accent, Theme.attention, Theme.zoneWarn, Theme.zoneOk, Theme.subtleText]

    private struct Point: Identifiable { let id = UUID(); let x: String; let y: Double; let series: String }

    private func points(_ r: WidgetResult) -> [Point] {
        let cols = r.columns.map(\.name)
        let cfg = widget.viz_config
        let x = cfg?.x_field ?? cols.first ?? ""
        let ys = cfg?.y_fields ?? [cfg?.y_field ?? (cols.count > 1 ? cols[1] : "")]
        return r.rows.flatMap { row in
            ys.compactMap { y in
                guard let v = row[y]?.doubleValue else { return nil }
                return Point(x: row[x]?.display ?? "", y: v, series: y)
            }
        }
    }

    @ViewBuilder private func content(_ r: WidgetResult) -> some View {
        switch widget.viz_type {
        case "kpi":
            let v = r.rows.first.flatMap { row in r.columns.compactMap { row[$0.name] }.first { $0.doubleValue != nil } ?? r.columns.first.flatMap { row[$0.name] } }
            Text(v.map { format($0) } ?? "—").font(Theme.display(40)).foregroundStyle(Theme.accent)
        case "bar":
            Chart(points(r)) { BarMark(x: .value("x", $0.x), y: .value("y", $0.y)).foregroundStyle(by: .value("s", $0.series)) }
                .chartForegroundStyleScale(range: Self.palette)
                .chartLegend(Set(points(r).map(\.series)).count > 1 ? .automatic : .hidden).frame(height: 180)
        case "line", "area":
            Chart(points(r)) {
                if widget.viz_type == "area" {
                    AreaMark(x: .value("x", $0.x), y: .value("y", $0.y)).foregroundStyle(by: .value("s", $0.series)).opacity(0.4)
                }
                LineMark(x: .value("x", $0.x), y: .value("y", $0.y)).foregroundStyle(by: .value("s", $0.series))
            }
            .chartForegroundStyleScale(range: Self.palette)
                .chartLegend(Set(points(r).map(\.series)).count > 1 ? .automatic : .hidden).frame(height: 180)
        case "pie", "donut":
            Chart(points(r)) {
                SectorMark(angle: .value("y", $0.y), innerRadius: widget.viz_type == "donut" ? .ratio(0.55) : .ratio(0), angularInset: 1)
                    .foregroundStyle(by: .value("x", $0.x))
            }
            .chartForegroundStyleScale(range: Self.palette).frame(height: 200)
        default:
            ScrollView(.horizontal) {
                Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
                    GridRow { ForEach(r.columns, id: \.name) { Text($0.name).font(.caption.weight(.semibold)) } }
                    ForEach(Array(r.rows.prefix(50).enumerated()), id: \.offset) { _, row in
                        GridRow { ForEach(r.columns, id: \.name) { Text(row[$0.name]?.display ?? "").font(.caption) } }
                    }
                }
            }
        }
    }

    private func format(_ v: AnyJSON) -> String {
        guard let d = v.doubleValue else { return v.display }
        return d.formatted(.number.precision(.fractionLength(0...2)))
    }
}
