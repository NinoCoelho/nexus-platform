// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import PDFKit

/// Imagem (zoom por pinça) ou PDF vindos de /vault/raw.
struct VaultMediaView: View {
    let path: String
    let kind: VaultKind
    @Environment(ServerStore.self) private var servers
    @State private var data: Data?
    @State private var error: String?
    @State private var scale: CGFloat = 1
    @GestureState private var pinch: CGFloat = 1

    var body: some View {
        Group {
            if let data {
                if kind == .pdf, let doc = PDFDocument(data: data) {
                    PDFKitView(document: doc)
                } else if let img = UIImage(data: data) {
                    ScrollView([.horizontal, .vertical]) {
                        Image(uiImage: img).resizable().scaledToFit()
                            .scaleEffect(max(1, scale * pinch))
                            .gesture(MagnifyGesture().updating($pinch) { v, s, _ in s = v.magnification }
                                .onEnded { scale = max(1, scale * $0.magnification) })
                            .onTapGesture(count: 2) { withAnimation { scale = scale > 1 ? 1 : 2 } }
                    }
                } else { ErrorBanner(message: L10n.tr("Formato não suportado")).padding() }
            } else if let error { ErrorBanner(message: error).padding() }
            else { ProgressView() }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Theme.background)
        .navigationTitle((path as NSString).lastPathComponent)
        .navigationBarTitleDisplayMode(.inline)
        .task {
            guard let c = servers.client else { return }
            do { data = try await c.vaultRawData(path: path) } catch { self.error = error.localizedDescription }
        }
    }
}

private struct PDFKitView: UIViewRepresentable {
    let document: PDFDocument
    func makeUIView(context: Context) -> PDFView {
        let v = PDFView(); v.autoScales = true; v.document = document; return v
    }
    func updateUIView(_ uiView: PDFView, context: Context) {}
}
