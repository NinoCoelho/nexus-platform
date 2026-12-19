// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Grafo de conhecimento. Mestre-detalhe: lista de entidades | vizinhança em grafo + relações.
/// Em iPhone (largura compacta) o NavigationSplitView vira pilha; em iPad mostra as duas colunas.
struct KnowledgeView: View {
    @Environment(ServerStore.self) private var servers
    @Environment(\.horizontalSizeClass) private var hSize
    @State private var entities: [KEntity] = []
    @State private var search = ""
    @State private var selection: Int? = ProcessInfo.processInfo.environment["NEXUS_DEBUG_ENTITY"].flatMap(Int.init)
    @State private var path: [Int] = []
    @State private var error: String?
    @State private var loading = true

    var body: some View {
        // iPad/iPhone grande em paisagem: lista | detalhe lado a lado. iPhone: lista que empurra o detalhe.
        if hSize == .regular {
            HStack(spacing: 0) {
                list.frame(width: 340)
                Divider()
                detail(for: selection)
            }
        } else {
            NavigationStack(path: $path) {
                list
                    .navigationDestination(for: Int.self) { id in
                        EntityDetailView(entityId: id) { path.append($0) }.id(id)
                    }
            }
            .onAppear { if let s = selection, path.isEmpty { path = [s] } }
        }
    }

    @ViewBuilder
    private func detail(for id: Int?) -> some View {
        if let id {
            EntityDetailView(entityId: id) { selection = $0 }.id(id)
        } else {
            ContentUnavailableView("Escolha uma entidade", systemImage: "point.3.connected.trianglepath.dotted",
                                   description: Text("Veja as conexões e as notas de origem."))
        }
    }

    private var list: some View {
        List {
            if let error { ErrorBanner(message: error) }
            if loading && entities.isEmpty { ProgressView() }
            ForEach(entities) { e in
                row(e)
            }
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .searchable(text: $search, prompt: "Buscar entidades")
        .task(id: search) {
            try? await Task.sleep(for: .milliseconds(250))
            guard !Task.isCancelled else { return }
            await load()
        }
    }

    @ViewBuilder
    private func row(_ e: KEntity) -> some View {
        let label = HStack {
            Circle().fill(GraphPalette.color(e.type)).frame(width: 10, height: 10)
            VStack(alignment: .leading, spacing: 1) {
                Text(e.name).lineLimit(1)
                if let t = e.type { Text(t).font(.caption2).foregroundStyle(Theme.subtleText) }
            }
            Spacer()
            Text("\(e.degree ?? 0)").font(.caption.monospacedDigit()).foregroundStyle(Theme.subtleText)
        }
        if hSize == .regular {
            Button { selection = e.id } label: { label }.buttonStyle(.plain)
                .listRowBackground(selection == e.id ? Theme.selected : Color.clear)
        } else {
            NavigationLink(value: e.id) { label }
        }
    }

    private func load() async {
        guard let c = servers.client else { return }
        do {
            entities = try await c.knowledgeEntities(search: search.trimmingCharacters(in: .whitespaces))
            error = nil
        } catch { self.error = error.localizedDescription }
        loading = false
    }
}

struct EntityDetailView: View {
    let entityId: Int
    var onSelect: (Int) -> Void
    @Environment(ServerStore.self) private var servers
    @Environment(\.horizontalSizeClass) private var hSize
    @State private var detail: KDetail?
    @State private var graph: KSubgraph?
    @State private var error: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if let error { ErrorBanner(message: error) }
                if let e = detail?.entity {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(e.name).font(Theme.display(26))
                        if let path = detail?.typePath, !path.isEmpty {
                            Text(path.joined(separator: " › ")).font(.caption).foregroundStyle(Theme.subtleText)
                        }
                        if let d = e.description, !d.isEmpty { Text(d).font(.callout).foregroundStyle(Theme.inkSecondary) }
                    }
                }
                if let graph, graph.nodes.count > 1 {
                    GraphCanvas(graph: graph, centerId: entityId, onSelect: onSelect)
                        .frame(height: hSize == .regular ? 460 : 300)
                        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 12))
                        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.border))
                }
                if let rels = detail?.relations, !rels.isEmpty {
                    Text("Relações").font(.headline)
                    ForEach(rels) { r in
                        Button { onSelect(r.entityId) } label: {
                            HStack(spacing: 8) {
                                Image(systemName: r.direction == "outgoing" ? "arrow.right" : "arrow.left").font(.caption).foregroundStyle(Theme.subtleText)
                                Text(r.relation).font(.caption).padding(.horizontal, 6).padding(.vertical, 2)
                                    .background(Theme.selected, in: Capsule())
                                Text(r.entityName).font(.callout).lineLimit(1)
                                Spacer(minLength: 0)
                            }
                        }
                        .buttonStyle(.plain)
                    }
                }
                if let chunks = detail?.chunks, !chunks.isEmpty {
                    Text("Notas de origem").font(.headline)
                    ForEach(chunks) { c in
                        Button { openInVault(c.sourcePath) } label: {
                            Label(c.heading.flatMap { $0.isEmpty ? nil : $0 } ?? (c.sourcePath as NSString).lastPathComponent, systemImage: "doc.text")
                                .font(.callout).lineLimit(1)
                        }
                        .buttonStyle(.plain).foregroundStyle(Theme.accent)
                    }
                }
            }
            .padding(16)
            .frame(maxWidth: 900, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .background(Theme.background)
        .navigationBarTitleDisplayMode(.inline)
        .task {
            guard let c = servers.client else { return }
            do {
                async let d = c.knowledgeDetail(id: entityId)
                async let g = c.knowledgeSubgraph(seed: entityId)
                detail = try await d
                graph = try? await g
            } catch { self.error = error.localizedDescription }
        }
    }
}

// MARK: - Grafo nativo

enum GraphPalette {
    static func color(_ type: String?) -> Color {
        guard let type, !type.isEmpty else { return ChartPalette.color(7) }
        return ChartPalette.color(abs(type.unicodeScalars.reduce(5381) { ($0 &* 33) &+ Int($1.value) }))
    }
}

/// Layout de forças (Fruchterman–Reingold simplificado). Roda uma vez, fora da main thread.
enum GraphLayout {
    static func positions(nodes: [KEntity], edges: [KEdge], centerId: Int) -> [Int: CGPoint] {
        let n = nodes.count
        guard n > 0 else { return [:] }
        var pos: [Int: CGPoint] = [:]
        for (i, node) in nodes.enumerated() {
            if node.id == centerId { pos[node.id] = .zero; continue }
            let a = 2 * Double.pi * Double(i) / Double(n)
            pos[node.id] = CGPoint(x: cos(a) * 120, y: sin(a) * 120)
        }
        let k = 70.0
        var temp = 60.0
        let idx = Set(nodes.map(\.id))
        let es = edges.filter { idx.contains($0.source) && idx.contains($0.target) && $0.source != $0.target }
        for _ in 0..<220 {
            var disp: [Int: CGVector] = [:]
            for a in nodes {
                var d = CGVector.zero
                for b in nodes where b.id != a.id {
                    let dx = pos[a.id]!.x - pos[b.id]!.x, dy = pos[a.id]!.y - pos[b.id]!.y
                    let dist = max(hypot(dx, dy), 0.5), f = k * k / dist
                    d.dx += dx / dist * f; d.dy += dy / dist * f
                }
                disp[a.id] = d
            }
            for e in es {
                let dx = pos[e.source]!.x - pos[e.target]!.x, dy = pos[e.source]!.y - pos[e.target]!.y
                let dist = max(hypot(dx, dy), 0.5), f = dist * dist / k
                disp[e.source]!.dx -= dx / dist * f; disp[e.source]!.dy -= dy / dist * f
                disp[e.target]!.dx += dx / dist * f; disp[e.target]!.dy += dy / dist * f
            }
            for a in nodes where a.id != centerId {
                let d = disp[a.id]!, len = max(hypot(d.dx, d.dy), 0.01), m = min(len, temp)
                // Gravidade leve para o centro mantém componentes soltos por perto.
                pos[a.id]!.x += d.dx / len * m - pos[a.id]!.x * 0.01
                pos[a.id]!.y += d.dy / len * m - pos[a.id]!.y * 0.01
            }
            temp = max(temp * 0.97, 1)
        }
        return pos
    }
}

struct GraphCanvas: View {
    let graph: KSubgraph
    let centerId: Int
    var onSelect: (Int) -> Void

    @State private var pos: [Int: CGPoint] = [:]
    @State private var pan: CGSize = .zero
    @State private var panBase: CGSize = .zero
    @State private var zoom: CGFloat = 1
    @State private var zoomBase: CGFloat = 1

    var body: some View {
        GeometryReader { geo in
            let mid = CGPoint(x: geo.size.width / 2, y: geo.size.height / 2)
            let fit = fitScale(geo.size)
            let toScreen: (CGPoint) -> CGPoint = { p in
                CGPoint(x: mid.x + pan.width + p.x * fit * zoom, y: mid.y + pan.height + p.y * fit * zoom)
            }
            Canvas { ctx, _ in
                for e in graph.edges {
                    guard let a = pos[e.source], let b = pos[e.target] else { continue }
                    var path = Path(); path.move(to: toScreen(a)); path.addLine(to: toScreen(b))
                    ctx.stroke(path, with: .color(Theme.borderStrong), lineWidth: 1)
                }
                for n in graph.nodes {
                    guard let p = pos[n.id] else { continue }
                    let c = toScreen(p), r = radius(n)
                    let rect = CGRect(x: c.x - r, y: c.y - r, width: r * 2, height: r * 2)
                    ctx.fill(Path(ellipseIn: rect), with: .color(GraphPalette.color(n.type)))
                    if n.id == centerId { ctx.stroke(Path(ellipseIn: rect.insetBy(dx: -3, dy: -3)), with: .color(Theme.accent), lineWidth: 2) }
                    if n.id == centerId || (n.degree ?? 0) >= 3 || zoom > 1.6 {
                        ctx.draw(Text(n.name).font(.system(size: 10)).foregroundStyle(Theme.ink), at: CGPoint(x: c.x, y: c.y + r + 8))
                    }
                }
            }
            .contentShape(Rectangle())
            .gesture(DragGesture(minimumDistance: 4)
                .onChanged { pan = CGSize(width: panBase.width + $0.translation.width, height: panBase.height + $0.translation.height) }
                .onEnded { _ in panBase = pan })
            .simultaneousGesture(MagnifyGesture()
                .onChanged { zoom = min(max(zoomBase * $0.magnification, 0.4), 6) }
                .onEnded { _ in zoomBase = zoom })
            .simultaneousGesture(SpatialTapGesture().onEnded { tap in
                // Nó mais próximo dentro de 24pt do toque.
                let hit = graph.nodes.compactMap { n -> (Int, CGFloat)? in
                    guard let p = pos[n.id] else { return nil }
                    let s = toScreen(p); return (n.id, hypot(s.x - tap.location.x, s.y - tap.location.y))
                }.min { $0.1 < $1.1 }
                if let hit, hit.1 < 24, hit.0 != centerId { onSelect(hit.0) }
            })
            .onTapGesture(count: 2) { withAnimation { pan = .zero; panBase = .zero; zoom = 1; zoomBase = 1 } }
        }
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .task(id: graph.nodes.count) {
            let nodes = graph.nodes, edges = graph.edges, c = centerId
            pos = await Task.detached(priority: .userInitiated) { GraphLayout.positions(nodes: nodes, edges: edges, centerId: c) }.value
        }
        .accessibilityLabel(Text("Grafo de conhecimento"))
    }

    private func radius(_ n: KEntity) -> CGFloat { 5 + min(CGFloat(n.degree ?? 0), 20) * 0.5 }

    private func fitScale(_ size: CGSize) -> CGFloat {
        guard !pos.isEmpty else { return 1 }
        let maxR = pos.values.map { max(abs($0.x), abs($0.y)) }.max() ?? 1
        return min(size.width, size.height) / 2 / max(maxR + 24, 1) * 0.9
    }
}
