// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import WebKit

/// Item of `GET /dashboards` (the same as the web Dashboards screen).
struct DashboardItem: Decodable, Identifiable, Equatable {
    var id: String
    var title: String?
    var slug: String?
    var widgets: Int?
    var updatedAt: String?
    var valid: Bool?
    var publishStatus: PublishStatus?

    struct PublishStatus: Decodable, Equatable {
        var status: String?
        var publishedAt: String?
        enum CodingKeys: String, CodingKey { case status; case publishedAt = "published_at" }
    }
    enum CodingKeys: String, CodingKey {
        case id, title, slug, widgets, valid
        case updatedAt = "updated_at"
        case publishStatus = "publish_status"
    }

    /// Only published dashboards have a viewer at `/d/<slug>`.
    var isPublished: Bool { publishStatus?.publishedAt != nil && (slug?.isEmpty == false) }
    var displayTitle: String { (title?.isEmpty == false ? title : nil) ?? id }
}

private struct DashboardList: Decodable { var dashboards: [DashboardItem] }

/// The user's dashboards (opens the published viewer), followed by `extra`
/// sections. Lives in the Apps tab, inside its navigation stack.
struct DashboardsView<Extra: View>: View {
    @ViewBuilder var extra: () -> Extra
    @Environment(ServerStore.self) private var servers
    @State private var items: [DashboardItem] = []
    @State private var loading = true
    @State private var error: String?

    var body: some View {
        List {
            if let error { Section { ErrorBanner(message: error) } }
            Section("Publicados") {
                if loading && items.isEmpty { ProgressView() }
                if !loading, error == nil, items.isEmpty {
                    Label("Nenhum dashboard.", systemImage: "info.circle").foregroundStyle(Theme.subtleText)
                }
                ForEach(items) { item in
                    if item.isPublished, let slug = item.slug {
                        NavigationLink { DashboardWebView(slug: slug, title: item.displayTitle) } label: { row(item) }
                    } else {
                        row(item).foregroundStyle(Theme.subtleText)
                    }
                }
            }
            extra()
        }
        .scrollContentBackground(.hidden)
        .navigationTitle("Painéis")
        .refreshable { await load() }
        .task(id: servers.sessionVersion) { await load() }
    }

    private func row(_ item: DashboardItem) -> some View {
        HStack {
            Image(systemName: "chart.bar.xaxis").foregroundStyle(item.isPublished ? Theme.accent : Theme.subtleText)
            VStack(alignment: .leading, spacing: 2) {
                Text(item.displayTitle).fontWeight(.semibold)
                Text(item.isPublished ? L10n.tr("Publicado") : L10n.tr("Não publicado"))
                    .font(.caption).foregroundStyle(Theme.subtleText)
            }
        }
    }

    private func load() async {
        guard let client = servers.client else { return }
        defer { loading = false }
        do {
            let r: DashboardList = try await client.get("dashboards")
            items = r.dashboards.filter { $0.valid != false }
            error = nil
        } catch {
            self.error = Self.friendly(error)
        }
    }

    /// The server responds `{"detail": "..."}`; without this the banner showed the raw JSON.
    private static func friendly(_ error: Error) -> String {
        let raw = error.localizedDescription
        if raw.contains("feature_disabled") || raw.contains("can_dashboards") {
            return L10n.tr("Dashboards não estão habilitados para o seu grupo (permissão can_dashboards). Peça ao administrador.")
        }
        if let data = raw.data(using: .utf8),
           let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            if let d = o["detail"] as? String { return d == "Not Found" ? L10n.tr("Este servidor ainda não tem dashboards (atualize o servidor).") : d }
        }
        return raw
    }
}

/// Gateway `/d/<slug>` viewer (the same SPA as the web). The embedded browser doesn't have the
/// session, so the token goes into `localStorage` before the page loads; without it the SPA
/// would redirect to login.
struct DashboardWebView: View {
    @Environment(ServerStore.self) private var servers
    let slug: String
    let title: String

    var body: some View {
        Group {
            if let base = servers.active?.serverURL {
                DashboardWebContainer(
                    url: base.appendingPathComponent("d").appendingPathComponent(slug),
                    token: servers.currentToken
                )
                .ignoresSafeArea(edges: .bottom)
            } else {
                ContentUnavailableView("Sem servidor", systemImage: "wifi.slash")
            }
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
    }
}

private struct DashboardWebContainer: UIViewRepresentable {
    let url: URL
    let token: String?

    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        if let token, let data = try? JSONEncoder().encode(token), let lit = String(data: data, encoding: .utf8) {
            cfg.userContentController.addUserScript(WKUserScript(
                source: "try { localStorage.setItem('nxp_token', \(lit)); } catch (e) {}",
                injectionTime: .atDocumentStart, forMainFrameOnly: true))
        }
        let web = WKWebView(frame: .zero, configuration: cfg)
        web.isOpaque = false
        web.backgroundColor = .clear
        web.scrollView.contentInsetAdjustmentBehavior = .automatic
        web.load(URLRequest(url: url))
        return web
    }

    func updateUIView(_ web: WKWebView, context: Context) {}
}
