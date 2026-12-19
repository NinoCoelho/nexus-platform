// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import WebKit

/// Ponte para exportar o diagrama já renderizado (PNG) a partir do botão Compartilhar.
@MainActor
final class MermaidBox {
    fileprivate weak var webView: WKWebView?

    /// PNG do diagrama (fundo opaco), renderizado dentro da página: SVG → canvas.
    func png(scale: Double = 3) async -> UIImage? {
        guard let webView else { return nil }
        let result = try? await webView.callAsyncJavaScript(
            "return await window.nexusPNG(scale)", arguments: ["scale": scale], in: nil, contentWorld: .page)
        guard let b64 = result as? String, let data = Data(base64Encoded: b64) else { return nil }
        return UIImage(data: data)
    }
}

/// Diagrama ```mermaid renderizado offline (mermaid.js empacotado no app) numa WKWebView.
/// Altura se ajusta ao conteúdo; `interactive` liga o zoom por pinça (tela cheia).
struct MermaidView: UIViewRepresentable {
    let code: String
    var box: MermaidBox? = nil
    var interactive = false
    @Binding var height: CGFloat
    @Binding var failure: String?
    @Environment(\.colorScheme) private var scheme

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.userContentController.add(WeakHandler(context.coordinator), name: "nx")
        let web = WKWebView(frame: .zero, configuration: config)
        web.isOpaque = false
        web.backgroundColor = .clear
        web.scrollView.backgroundColor = .clear
        web.scrollView.isScrollEnabled = interactive
        web.scrollView.bounces = interactive
        web.scrollView.showsHorizontalScrollIndicator = false
        web.scrollView.showsVerticalScrollIndicator = false
        box?.webView = web
        context.coordinator.load(into: web, dark: scheme == .dark)
        return web
    }

    func updateUIView(_ web: WKWebView, context: Context) {
        context.coordinator.parent = self
        box?.webView = web
        // Tema mudou: recarrega com as cores certas.
        if context.coordinator.dark != (scheme == .dark) { context.coordinator.load(into: web, dark: scheme == .dark) }
    }

    static func dismantleUIView(_ web: WKWebView, coordinator: Coordinator) {
        web.configuration.userContentController.removeScriptMessageHandler(forName: "nx")
    }

    final class Coordinator: NSObject, WKScriptMessageHandler {
        var parent: MermaidView
        var dark = false
        init(_ parent: MermaidView) { self.parent = parent }

        func load(into web: WKWebView, dark: Bool) {
            self.dark = dark
            guard let dir = Self.prepareDirectory() else { parent.failure = "mermaid.js ausente no app"; return }
            let page = dir.appendingPathComponent("page-\(UUID().uuidString).html")
            do {
                try Self.html(code: parent.code, dark: dark, interactive: parent.interactive)
                    .write(to: page, atomically: true, encoding: .utf8)
            } catch { parent.failure = error.localizedDescription; return }
            web.loadFileURL(page, allowingReadAccessTo: dir)
            DispatchQueue.main.asyncAfter(deadline: .now() + 30) { try? FileManager.default.removeItem(at: page) }
        }

        func userContentController(_ c: WKUserContentController, didReceive message: WKScriptMessage) {
            guard let body = message.body as? [String: Any] else { return }
            if let err = body["error"] as? String {
                parent.failure = err
            } else if let h = body["h"] as? Double, h > 0 {
                parent.failure = nil
                parent.height = CGFloat(h)
            }
        }

        /// Copia mermaid.min.js para o Caches (loadFileURL precisa de um diretório legível junto da página).
        private static func prepareDirectory() -> URL? {
            let fm = FileManager.default
            let dir = fm.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("mermaid", isDirectory: true)
            try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
            let dest = dir.appendingPathComponent("mermaid.min.js")
            guard let src = Bundle.main.url(forResource: "mermaid.min", withExtension: "js") else { return nil }
            let srcSize = (try? src.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
            let dstSize = (try? dest.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? -1
            if srcSize != dstSize {
                try? fm.removeItem(at: dest)
                do { try fm.copyItem(at: src, to: dest) } catch { return nil }
            }
            return dir
        }

        private static func html(code: String, dark: Bool, interactive: Bool) -> String {
            let json = (try? String(data: JSONEncoder().encode(code), encoding: .utf8)) ?? "\"\""
            let bg = dark ? "#1E1C17" : "#FBF9F5"
            let vars = dark
                ? ##"{darkMode:true,background:"#1E1C17",primaryColor:"#25221C",primaryTextColor:"#ECE6DA",primaryBorderColor:"#3D382E",lineColor:"#958C7C",secondaryColor:"#1D3532",tertiaryColor:"#1E1C17"}"##
                : ##"{darkMode:false,background:"#FBF9F5",primaryColor:"#FFFDF9",primaryTextColor:"#1F1C17",primaryBorderColor:"#CFC6B6",lineColor:"#6F675A",secondaryColor:"#E1ECEA",tertiaryColor:"#F5F2EC"}"##
            return """
            <!doctype html><html><head><meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1, minimum-scale=1, maximum-scale=\(interactive ? 8 : 1), user-scalable=\(interactive ? "yes" : "no")">
            <style>html,body{margin:0;background:transparent;-webkit-text-size-adjust:none}
            #d{padding:6px;text-align:center}#d svg{max-width:100%;height:auto}</style>
            <script src="mermaid.min.js"></script></head><body><div id="d"></div><script>
            const post = (o) => window.webkit.messageHandlers.nx.postMessage(o);
            mermaid.initialize({startOnLoad:false, securityLevel:"strict", theme:"base", htmlLabels:false,
              flowchart:{htmlLabels:false}, themeVariables:Object.assign(\(vars),{fontFamily:"-apple-system, sans-serif"})});
            mermaid.render("nx-g", \(json)).then((r) => {
              document.getElementById("d").innerHTML = r.svg;
              const s = document.querySelector("#d svg");
              if (s) { s.removeAttribute("height"); s.style.maxWidth = "100%"; }
              post({h: document.getElementById("d").getBoundingClientRect().height + 12});
            }).catch((e) => { document.getElementById("dnx-g")?.remove(); post({error: String((e && e.message) || e)}); });
            window.nexusPNG = (scale) => new Promise((resolve, reject) => {
              const s = document.querySelector("#d svg");
              if (!s) return reject("sem diagrama");
              const r = s.getBoundingClientRect();
              const clone = s.cloneNode(true);
              clone.setAttribute("width", r.width); clone.setAttribute("height", r.height);
              clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
              const pad = 16, img = new Image();
              img.onload = () => {
                const c = document.createElement("canvas");
                c.width = (r.width + pad * 2) * scale; c.height = (r.height + pad * 2) * scale;
                const x = c.getContext("2d");
                x.fillStyle = "\(bg)"; x.fillRect(0, 0, c.width, c.height);
                x.drawImage(img, pad * scale, pad * scale, r.width * scale, r.height * scale);
                resolve(c.toDataURL("image/png").split(",")[1]);
              };
              img.onerror = () => reject("falha ao exportar");
              img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(clone));
            });
            </script></body></html>
            """
        }
    }
}

/// WKUserContentController retém o handler: este wrapper fraco evita o ciclo com o Coordinator.
private final class WeakHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(_ target: WKScriptMessageHandler) { self.target = target }
    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
        target?.userContentController(c, didReceive: m)
    }
}
