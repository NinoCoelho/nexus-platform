// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// "Editorial / paper" tokens — mirror web/src/styles/tokens.css:
/// warm paper, ink, teal as the only accent, vermilion for
/// attention. Light and dark resolved dynamically.
enum Theme {
    enum Space {
        static let xs: CGFloat = 4, s: CGFloat = 8, m: CGFloat = 12, l: CGFloat = 16, xl: CGFloat = 20
    }
    enum Radius {
        static let small: CGFloat = 8, card: CGFloat = 14, bubble: CGFloat = 20
    }
    enum Size {
        static let target: CGFloat = 44
        /// Dense rows and strips.
        static let compactTarget: CGFloat = 36
        /// Widest comfortable line on iPad.
        static let readingWidth: CGFloat = 760
    }

    private static func dynamic(light: UInt32, dark: UInt32) -> Color {
        Color(uiColor: UIColor { trait in
            let hex = trait.userInterfaceStyle == .dark ? dark : light
            return UIColor(
                red: CGFloat((hex >> 16) & 0xFF) / 255,
                green: CGFloat((hex >> 8) & 0xFF) / 255,
                blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
        })
    }

    // Surfaces
    static let background = dynamic(light: 0xF5F2EC, dark: 0x15140F)
    static let panel = dynamic(light: 0xFBF9F5, dark: 0x1E1C17)
    static let elevated = dynamic(light: 0xFFFDF9, dark: 0x25221C)
    static let selected = dynamic(light: 0xE1ECEA, dark: 0x1D3532)
    static let border = dynamic(light: 0xE2DBCF, dark: 0x2F2B23)
    static let borderStrong = dynamic(light: 0xCFC6B6, dark: 0x3D382E)

    // Texto
    static let ink = dynamic(light: 0x1F1C17, dark: 0xECE6DA)
    static let inkSecondary = dynamic(light: 0x4E483E, dark: 0xB9B1A2)
    static let subtleText = dynamic(light: 0x6F675A, dark: 0x958C7C)
    static let onPrimary = dynamic(light: 0xF8F5EF, dark: 0x15140F)

    // Color with meaning
    static let accent = dynamic(light: 0x0F5C57, dark: 0x5FB3A8)
    static let attention = dynamic(light: 0xC2410C, dark: 0xE8743B)
    static let danger = dynamic(light: 0xB42318, dark: 0xF0877B)
    static let dangerBackground = dynamic(light: 0xFBE9E6, dark: 0x33201D)
    static let attentionBackground = dynamic(light: 0xFBEEE6, dark: 0x33200F)

    // Context ring: sage -> ochre -> vermilion
    static let zoneOk = dynamic(light: 0x6B8F71, dark: 0x8FB394)
    static let zoneWarn = dynamic(light: 0xC08A2B, dark: 0xD9A441)
    static let zoneHot = dynamic(light: 0xC2410C, dark: 0xE8743B)
    static let zoneTrack = dynamic(light: 0xE2DBCF, dark: 0x2F2B23)

    // Bubbles: the user gets a slightly tinted paper; the bot stays on the page, no box.
    static let bubbleUser = dynamic(light: 0xE9E3D6, dark: 0x2A2720)
    static let bubbleBot = Color.clear

    // Typography: reading serif for content; SF (system) in the interface.
    static func reading(_ size: CGFloat = 17.5, weight: Font.Weight = .regular, italic: Bool = false) -> Font {
        let name: String
        let bold = weight == .semibold || weight == .bold || weight == .heavy || weight == .black
        switch (bold, italic) {
        case (false, false): name = "Newsreader-Regular"
        case (true, false): name = "Newsreader-SemiBold"
        case (false, true): name = "Newsreader-Italic"
        case (true, true): name = "Newsreader-SemiBoldItalic"
        }
        return .custom(name, size: size, relativeTo: .body)
    }

    static func display(_ size: CGFloat = 34) -> Font {
        .custom("Newsreader-SemiBold", size: size, relativeTo: .largeTitle)
    }
}

struct Badge: View {
    let text: String
    var body: some View {
        Text(text)
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(Theme.accent.opacity(0.18), in: Capsule())
            .foregroundStyle(Theme.accent)
    }
}

struct ErrorBanner: View {
    let message: String
    /// nil → plain banner (list sections). Non-nil → toast form: the chat
    /// screen shows errors even when history is on screen, with a close
    /// button that clears the error.
    var onDismiss: (() -> Void)? = nil

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Label(message, systemImage: "wifi.exclamationmark")
                .font(.footnote)
                .foregroundStyle(Theme.danger)
            Spacer(minLength: 0)
            if let onDismiss {
                Button {
                    onDismiss()
                } label: {
                    Image(systemName: "xmark")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(Theme.danger.opacity(0.7))
                }
                .accessibilityLabel("Dispensar aviso")
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.dangerBackground, in: RoundedRectangle(cornerRadius: 8))
    }
}
