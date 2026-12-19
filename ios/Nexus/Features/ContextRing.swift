// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Anel de ocupação do contexto da conversa (espelha web ContextRing):
/// enche com a fração usada e muda de cor por zona — sálvia, ocre, vermelhão.
struct ContextRing: View {
    let snapshot: ContextSnapshot?
    var size: CGFloat = 22

    private var pct: Double { max(0, min(100, snapshot?.pct ?? 0)) }

    private var color: Color {
        switch snapshot?.level ?? .ok {
        case .ok: return Theme.zoneOk
        case .warn: return Theme.zoneWarn
        case .hot: return Theme.zoneHot
        }
    }

    var body: some View {
        ZStack {
            Circle().stroke(Theme.zoneTrack, lineWidth: 2.5)
            Circle()
                .trim(from: 0, to: pct / 100)
                .stroke(color, style: StrokeStyle(lineWidth: 2.5, lineCap: .round))
                .rotationEffect(.degrees(-90))
                .animation(.easeOut(duration: 0.4), value: pct)
        }
        .frame(width: size, height: size)
        .padding(4)
        .contentShape(Rectangle())
        .accessibilityElement()
        .accessibilityLabel(ContextCard.summary(snapshot))
    }
}

/// Cartão explicativo (toque no anel).
struct ContextCard: View {
    let snapshot: ContextSnapshot?

    static func compact(_ n: Int) -> String {
        let locale = LanguageStore.shared.locale
        func one(_ v: Double, _ suffix: String) -> String {
            v.formatted(.number.precision(.fractionLength(0...1)).locale(locale)) + suffix
        }
        if n >= 1_000_000 { return one(Double(n) / 1_000_000, "M") }
        if n >= 10_000 { return "\(n / 1000)k" }
        if n >= 1000 { return one(Double(n) / 1000, "k") }
        return n.formatted(.number.locale(locale))
    }

    static func summary(_ s: ContextSnapshot?) -> String {
        guard let s else { return L10n.tr("Contexto ainda vazio") }
        return L10n.tr("Contexto: \(Int(s.pct.rounded()))% usado (\(compact(s.used)) de \(compact(s.window)) tokens)")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                ContextRing(snapshot: snapshot, size: 28)
                Text(snapshot.map { L10n.tr("\(Int($0.pct.rounded()))% do contexto") } ?? L10n.tr("Contexto vazio"))
                    .font(.headline)
            }
            if let snapshot {
                Text("\(Self.compact(snapshot.used)) de \(Self.compact(snapshot.window)) tokens")
                    .font(.subheadline.monospacedDigit())
            }
            Text("Perto do limite, a conversa é resumida sozinha. O assistente ainda consegue buscar o que foi resumido.")
                .font(.footnote)
                .foregroundStyle(Theme.subtleText)
        }
        .padding(16)
        .frame(width: 280, alignment: .leading)
    }
}
