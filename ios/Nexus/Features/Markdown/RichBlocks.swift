// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import Charts

// MARK: - Paleta (mesma do web: --rm-c1..8)

enum ChartPalette {
    private static func dyn(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(UIColor { $0.userInterfaceStyle == .dark ? UIColor(hex: dark) : UIColor(hex: light) })
    }
    static let colors: [Color] = [
        dyn(0x3B6EA8, 0x6E9BD1), dyn(0x4F8A6B, 0x6FB08E), dyn(0xC58A2B, 0xDCAA55), dyn(0xB9503F, 0xD57C6B),
        dyn(0x7A5AA8, 0xA68BD1), dyn(0xB25A85, 0xD68AAE), dyn(0x3F8F94, 0x6CB5BA), dyn(0xC06A2F, 0xE0905A),
    ]
    static func color(_ i: Int) -> Color { colors[i % colors.count] }
}

private extension UIColor {
    convenience init(hex: UInt32) {
        self.init(red: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
    }
}

// MARK: - Exportação para imagem

@MainActor
enum BlockExport {
    /// Renderiza uma view SwiftUI como PNG (fundo opaco, 3x) para compartilhar.
    static func image<V: View>(_ view: V, dark: Bool) -> UIImage? {
        let card = view
            .padding(16)
            .background(Theme.panel)
            .environment(\.colorScheme, dark ? .dark : .light)
        let r = ImageRenderer(content: card)
        r.scale = 3
        return r.uiImage
    }

    static func csv(header: [String], rows: [[String]]) -> String {
        func esc(_ s: String) -> String {
            s.contains(where: { ",\"\n;".contains($0) }) ? "\"" + s.replacingOccurrences(of: "\"", with: "\"\"") + "\"" : s
        }
        return ([header] + rows).map { $0.map(esc).joined(separator: ",") }.joined(separator: "\n")
    }

    /// Arquivo temporário (nome legível) para o share sheet.
    static func file(named name: String, _ text: String) -> URL? {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("share-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let url = dir.appendingPathComponent(name)
        do { try text.write(to: url, atomically: true, encoding: .utf8); return url } catch { return nil }
    }
}

private struct ShareItems: Identifiable {
    let id = UUID()
    let items: [Any]
}

// MARK: - Moldura com expandir + compartilhar

/// Cabeçalho com "expandir" (tela cheia, com zoom) e "compartilhar" só da visualização.
struct BlockChrome<Inline: View, Full: View>: View {
    var title: String?
    var fullTitle: String
    /// Itens do share sheet; nil = nada a compartilhar (ex.: render falhou).
    let share: () async -> [Any]?
    /// Opcional: segundo formato (ex.: CSV de uma tabela).
    var extraShare: (label: String, items: () -> [Any]?)? = nil
    /// Conteúdo com rolagem/zoom próprios (WKWebView): a tela cheia não o envolve em ScrollView.
    var selfScrolling = false
    @ViewBuilder let inline: () -> Inline
    @ViewBuilder let full: () -> Full

    @State private var showFull = false
    @State private var shareItems: ShareItems?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 4) {
                if let title, !title.isEmpty {
                    Text(title).font(.footnote.weight(.semibold)).foregroundStyle(Theme.inkSecondary).lineLimit(2)
                }
                Spacer(minLength: 0)
                shareControl
                button("arrow.up.left.and.arrow.down.right", label: "Expandir") { showFull = true }
            }
            inline()
        }
        .padding(10)
        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.border))
        .fullScreenCover(isPresented: $showFull) {
            BlockFullScreen(title: fullTitle, share: share, extraShare: extraShare, selfScrolling: selfScrolling, content: full)
        }
        .sheet(item: $shareItems) { ActivityShareSheet(items: $0.items) }
    }

    @ViewBuilder
    private var shareControl: some View {
        if let extraShare {
            Menu {
                Button { run() } label: { Label("Compartilhar imagem", systemImage: "photo") }
                Button { if let i = extraShare.items() { shareItems = ShareItems(items: i) } } label: {
                    Label(extraShare.label, systemImage: "tablecells")
                }
            } label: { icon("square.and.arrow.up") }
            .accessibilityLabel(Text("Compartilhar"))
        } else {
            button("square.and.arrow.up", label: "Compartilhar") { run() }
        }
    }

    private func run() {
        Task { if let items = await share() { shareItems = ShareItems(items: items) } }
    }

    private func button(_ symbol: String, label: LocalizedStringKey, _ action: @escaping () -> Void) -> some View {
        Button(action: action) { icon(symbol) }.buttonStyle(.plain).accessibilityLabel(Text(label))
    }

    private func icon(_ symbol: String) -> some View {
        Image(systemName: symbol).font(.system(size: 14, weight: .medium)).foregroundStyle(Theme.subtleText)
            .frame(width: 32, height: 32).contentShape(Rectangle())
    }
}

/// Tela cheia: rolagem nos dois eixos + pinça para ampliar (toque duplo restaura).
struct BlockFullScreen<Content: View>: View {
    let title: String
    let share: () async -> [Any]?
    var extraShare: (label: String, items: () -> [Any]?)?
    var selfScrolling = false
    @ViewBuilder let content: () -> Content

    @Environment(\.dismiss) private var dismiss
    @State private var zoom: CGFloat = 1
    @State private var base: CGFloat = 1
    @State private var shareItems: ShareItems?

    var body: some View {
        NavigationStack {
            Group {
                if selfScrolling {
                    content()
                } else {
                    ScrollView([.horizontal, .vertical]) {
                        content()
                            .scaleEffect(zoom, anchor: .topLeading)
                            .frame(maxWidth: .infinity, alignment: .topLeading)
                            .padding()
                    }
                    .gesture(MagnifyGesture().onChanged { zoom = min(max(base * $0.magnification, 0.5), 6) }.onEnded { _ in base = zoom })
                    .onTapGesture(count: 2) { withAnimation { zoom = 1; base = 1 } }
                }
            }
            .background(Theme.background)
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Fechar") { dismiss() } }
                ToolbarItem(placement: .primaryAction) {
                    if let extraShare {
                        Menu {
                            Button { Task { if let i = await share() { shareItems = ShareItems(items: i) } } } label: {
                                Label("Compartilhar imagem", systemImage: "photo")
                            }
                            Button { if let i = extraShare.items() { shareItems = ShareItems(items: i) } } label: {
                                Label(extraShare.label, systemImage: "tablecells")
                            }
                        } label: { Image(systemName: "square.and.arrow.up") }
                    } else {
                        Button { Task { if let i = await share() { shareItems = ShareItems(items: i) } } } label: {
                            Image(systemName: "square.and.arrow.up")
                        }
                        .accessibilityLabel(Text("Compartilhar"))
                    }
                }
            }
            .sheet(item: $shareItems) { ActivityShareSheet(items: $0.items) }
        }
    }
}

// MARK: - Gráfico

struct ChartPlot: View {
    let spec: ChartSpec
    let data: ChartSeriesData
    var width: CGFloat?
    var height: CGFloat = 260

    private var kind: ChartKind { spec.kind ?? .bar }
    private var rotate: Bool { data.rows.count > 6 || data.rows.contains { $0.x.count > 10 } }
    private var yAxisTitle: String? { spec.yLabel }

    var body: some View {
        chart
            .chartLegend(data.series.count > 1 ? .visible : .hidden)
            .chartForegroundStyleScale(domain: data.series, range: data.series.indices.map { ChartPalette.color($0) })
            .chartXAxis {
                AxisMarks { _ in
                    AxisGridLine(); AxisTick()
                    AxisValueLabel(orientation: rotate ? .verticalReversed : .horizontal).font(.caption2)
                }
            }
            .chartYAxis { AxisMarks { _ in AxisGridLine(); AxisValueLabel().font(.caption2) } }
            .frame(width: width, height: height)
    }

    @ViewBuilder
    private var chart: some View {
        switch kind {
        case .pie:
            Chart {
                ForEach(Array(data.rows.enumerated()), id: \.offset) { i, row in
                    if let v = row.values.first ?? nil, v > 0 {
                        SectorMark(angle: .value("v", v), innerRadius: .ratio(0.45), angularInset: 1)
                            .foregroundStyle(ChartPalette.color(i))
                            .annotation(position: .overlay) {
                                Text(row.x).font(.system(size: 9)).foregroundStyle(.white).lineLimit(1)
                            }
                    }
                }
            }
            .chartForegroundStyleScale(domain: data.rows.map(\.x), range: data.rows.indices.map { ChartPalette.color($0) })
        case .scatter:
            Chart {
                ForEach(Array(data.rows.enumerated()), id: \.offset) { _, row in
                    if let x = ChartParser.toNumber(row.x), let y = row.values.first ?? nil {
                        PointMark(x: .value("x", x), y: .value(data.series.first ?? "y", y))
                            .foregroundStyle(ChartPalette.color(0))
                    }
                }
            }
        default:
            Chart {
                ForEach(Array(data.series.enumerated()), id: \.offset) { si, name in
                    ForEach(Array(data.rows.enumerated()), id: \.offset) { _, row in
                        if let v = row.values[si] { mark(name: name, x: row.x, y: v) }
                    }
                }
            }
        }
    }

    @ChartContentBuilder
    private func mark(name: String, x: String, y: Double) -> some ChartContent {
        switch kind {
        case .line:
            LineMark(x: .value("x", x), y: .value(name, y), series: .value("s", name))
                .interpolationMethod(.monotone).foregroundStyle(by: .value("s", name))
            PointMark(x: .value("x", x), y: .value(name, y)).symbolSize(24).foregroundStyle(by: .value("s", name))
        case .area:
            AreaMark(x: .value("x", x), y: .value(name, y), series: .value("s", name), stacking: .unstacked)
                .interpolationMethod(.monotone).foregroundStyle(by: .value("s", name)).opacity(0.3)
            LineMark(x: .value("x", x), y: .value(name, y), series: .value("s", name))
                .interpolationMethod(.monotone).foregroundStyle(by: .value("s", name))
        case .stackedBar:
            BarMark(x: .value("x", x), y: .value(name, y)).foregroundStyle(by: .value("s", name))
        default:
            BarMark(x: .value("x", x), y: .value(name, y))
                .position(by: .value("s", name)).foregroundStyle(by: .value("s", name)).cornerRadius(3)
        }
    }

    /// Largura confortável para `count` categorias.
    static func naturalWidth(rows: Int) -> CGFloat { max(320, CGFloat(rows) * 54) }
}

struct ChartBlockView: View {
    let code: String
    let table: MdTable?
    @Environment(\.colorScheme) private var scheme

    private var spec: ChartSpec { ChartParser.parse(code) }

    var body: some View {
        switch Result(catching: { try ChartParser.resolve(spec, table: table) }) {
        case .failure(let e):
            VStack(alignment: .leading, spacing: 6) {
                Label(L10n.tr("Gráfico inválido") + ": " + e.localizedDescription, systemImage: "exclamationmark.triangle")
                    .font(.footnote).foregroundStyle(Theme.danger)
                CodeBlockView(lang: "chart", code: code)
            }
        case .success(let data):
            let spec = self.spec
            let wide = ChartPlot.naturalWidth(rows: data.rows.count)
            BlockChrome(
                title: spec.title, fullTitle: spec.title ?? L10n.tr("Gráfico"),
                share: { @MainActor in
                    BlockExport.image(card(spec, data, width: max(wide, 720)), dark: scheme == .dark).map { [$0] }
                },
                inline: {
                    GeometryReader { geo in
                        ScrollView(.horizontal, showsIndicators: false) {
                            ChartPlot(spec: spec, data: data, width: spec.kind == .pie ? geo.size.width : max(geo.size.width, wide))
                        }
                    }
                    .frame(height: 260)
                },
                full: { ChartPlot(spec: spec, data: data, width: max(wide, 720), height: 420) }
            )
        }
    }

    private func card(_ spec: ChartSpec, _ data: ChartSeriesData, width: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            if let t = spec.title { Text(t).font(.headline).foregroundStyle(Theme.ink) }
            ChartPlot(spec: spec, data: data, width: width, height: 420)
        }
    }
}

// MARK: - Mermaid

struct MermaidBlockView: View {
    let code: String
    @State private var box = MermaidBox()
    @State private var height: CGFloat = 120
    @State private var failure: String?

    var body: some View {
        if let failure {
            VStack(alignment: .leading, spacing: 6) {
                Label(L10n.tr("Diagrama inválido") + ": " + failure, systemImage: "exclamationmark.triangle")
                    .font(.footnote).foregroundStyle(Theme.danger).lineLimit(4)
                CodeBlockView(lang: "mermaid", code: code)
            }
        } else {
            BlockChrome(
                title: nil, fullTitle: L10n.tr("Diagrama"),
                share: { @MainActor in await box.png().map { [$0] } },
                selfScrolling: true,
                inline: {
                    MermaidView(code: code, box: box, height: $height, failure: $failure)
                        .frame(height: min(max(height, 60), 900))
                },
                full: { MermaidFull(code: code) }
            )
        }
    }
}

/// Diagrama em tela cheia: usa a própria rolagem/zoom da WKWebView.
private struct MermaidFull: View {
    let code: String
    @State private var height: CGFloat = 600
    @State private var failure: String?
    var body: some View {
        MermaidView(code: code, interactive: true, height: $height, failure: $failure)
            .containerRelativeFrame([.horizontal, .vertical])
    }
}
