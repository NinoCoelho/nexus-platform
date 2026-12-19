// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import QuickLook

/// Arquivos binários do vault (pptx, docx, xlsx, Pages, áudio, vídeo, zip…):
/// baixa para um arquivo temporário com o nome original e abre no QuickLook,
/// com botão de compartilhar.
struct VaultDocumentView: View {
    let path: String
    @Environment(ServerStore.self) private var servers
    @State private var url: URL?
    @State private var error: String?
    @State private var showShare = false

    var body: some View {
        Group {
            if let url {
                QuickLookPreview(url: url).ignoresSafeArea(edges: .bottom)
            } else if let error {
                ErrorBanner(message: error).padding()
            } else {
                VStack(spacing: 10) {
                    ProgressView()
                    Text("Baixando…").font(.footnote).foregroundStyle(Theme.subtleText)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: error != nil ? .top : .center)
        .background(Theme.background)
        .navigationTitle((path as NSString).lastPathComponent)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if url != nil {
                ToolbarItem(placement: .primaryAction) {
                    Button { showShare = true } label: { Image(systemName: "square.and.arrow.up") }
                }
            }
        }
        .sheet(isPresented: $showShare) { if let url { ActivityShareSheet(items: [url]) } }
        .task { await load() }
    }

    private func load() async {
        guard let c = servers.client else { return }
        do {
            let data = try await c.vaultRawData(path: path)
            guard !data.isEmpty else { error = L10n.tr("(arquivo vazio)"); return }
            // Pasta única por download: o QuickLook mostra o nome real do arquivo.
            let dir = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
                .appendingPathComponent("vault-docs/\(UUID().uuidString)", isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let file = dir.appendingPathComponent((path as NSString).lastPathComponent)
            try data.write(to: file, options: .atomic)
            url = file
        } catch { self.error = error.localizedDescription }
    }
}

private struct QuickLookPreview: UIViewControllerRepresentable {
    let url: URL

    func makeCoordinator() -> Coordinator { Coordinator(url) }

    func makeUIViewController(context: Context) -> QLPreviewController {
        let vc = QLPreviewController()
        vc.dataSource = context.coordinator
        return vc
    }

    func updateUIViewController(_ vc: QLPreviewController, context: Context) {}

    final class Coordinator: NSObject, QLPreviewControllerDataSource {
        let url: URL
        init(_ url: URL) { self.url = url }
        func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }
        func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem { url as NSURL }
    }
}
