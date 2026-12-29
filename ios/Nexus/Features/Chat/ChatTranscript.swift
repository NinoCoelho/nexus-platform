// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// The messages, newest at the bottom. The scroll view keeps itself pinned
/// while the reader is at the end and stays put once they scroll up.
struct ChatTranscript: View {
    let model: ChatSessionModel
    let options: ChatOptions
    let search: ChatSearch
    let client: NexusClient?
    let onSelect: (String) -> Void

    @State private var position = ScrollPosition(edge: .bottom)
    @State private var atBottom = true

    /// Distance to the end that still counts as "at the bottom".
    private static let slack: CGFloat = 80

    var body: some View {
        let items = model.items
        let latestPlan = items.last {
            if case .turn(let turn) = $0 { return turn.plan != nil }
            return false
        }?.id
        ScrollView {
            LazyVStack(spacing: 0) {
                if model.hasOlder {
                    Button("Carregar mensagens anteriores") { Task { await model.loadOlder() } }
                        .font(.footnote)
                        .frame(maxWidth: .infinity, minHeight: Theme.Size.target)
                }
                ForEach(Array(items.enumerated()), id: \.element.id) { index, item in
                    let previous = index > 0 ? items[index - 1] : nil
                    let day = ChatDates.separator(for: item, after: previous)
                    VStack(spacing: 0) {
                        if let day { DayHeader(label: day) }
                        row(item, latestPlan: latestPlan)
                            .padding(.top, gap(item, previous, dayChanged: day != nil))
                    }
                    // Inside the row: padding around the scroll target layout
                    // makes the scroll view shift sideways by that amount.
                    .padding(.horizontal, Theme.Space.m)
                    .id(item.id)
                }
                // A turn with no output yet has no item to carry the status.
                if model.running, items.last?.isUser != false {
                    TurnStatusLine(status: model.state.status)
                        .padding(.top, Theme.Space.m)
                        .padding(.horizontal, Theme.Space.m)
                }
            }
            .scrollTargetLayout()
            .padding(.vertical, Theme.Space.m)
            .frame(maxWidth: Theme.Size.readingWidth)
            .frame(maxWidth: .infinity)
        }
        .scrollPosition($position)
        .defaultScrollAnchor(.bottom, for: .initialOffset)
        .defaultScrollAnchor(.top, for: .alignment)
        .defaultScrollAnchor(atBottom ? .bottom : .top, for: .sizeChanges)
        .scrollDismissesKeyboard(.interactively)
        .onScrollGeometryChange(for: Bool.self) { geometry in
            geometry.visibleRect.maxY >= geometry.contentSize.height - Self.slack
        } action: { _, value in
            atBottom = value
        }
        .overlay {
            if !model.loaded && items.isEmpty { ProgressView() }
        }
        .overlay(alignment: .bottom) {
            if !atBottom {
                Button {
                    withAnimation { position.scrollTo(edge: .bottom) }
                } label: {
                    Image(systemName: "chevron.down")
                        .frame(width: Theme.Size.compactTarget, height: Theme.Size.compactTarget)
                }
                .buttonStyle(.glass)
                .buttonBorderShape(.circle)
                .accessibilityLabel("Ir para a mensagem mais recente")
                .padding(.bottom, Theme.Space.s)
                .transition(.opacity.combined(with: .scale(scale: 0.8)))
            }
        }
        .animation(.easeInOut(duration: 0.2), value: atBottom)
        .onChange(of: items.last(where: \.isUser)?.id) { _, _ in
            // The reader's own message always comes into view.
            position.scrollTo(edge: .bottom)
        }
        .onChange(of: model.loaded) { _, loaded in
            if loaded { position.scrollTo(edge: .bottom) }
        }
        .onChange(of: search.jump) { _, _ in
            if let id = search.current { withAnimation { position.scrollTo(id: id, anchor: .center) } }
        }
    }

    @ViewBuilder
    private func row(_ item: TranscriptItem, latestPlan: String?) -> some View {
        switch item {
        case .user(_, let message):
            UserBubble(message: message, highlight: search.highlight, client: client,
                       localData: model.localData, onSelect: onSelect)
        case .turn(let turn):
            TurnView(turn: turn, model: model, options: options, client: client,
                     highlight: search.highlight, latestPlan: turn.id == latestPlan, onSelect: onSelect)
        }
    }

    private func gap(_ item: TranscriptItem, _ previous: TranscriptItem?, dayChanged: Bool) -> CGFloat {
        guard previous != nil else { return 0 }
        return dayChanged ? Theme.Space.l : item.isUser ? Theme.Space.xl : Theme.Space.m
    }
}

private struct DayHeader: View {
    let label: String
    var body: some View {
        Text(label)
            .font(.caption2.weight(.semibold))
            .foregroundStyle(Theme.subtleText)
            .padding(.horizontal, 10)
            .padding(.vertical, Theme.Space.xs)
            .background(Theme.subtleText.opacity(0.08), in: Capsule())
            .frame(maxWidth: .infinity)
            .padding(.top, 10)
            .accessibilityAddTraits(.isHeader)
    }
}

/// Day grouping of the transcript.
@MainActor
enum ChatDates {
    private static let key: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd"
        return f
    }()
    private static let zoned = ISO8601DateFormatter()
    private static let fractional: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    /// Server timestamps sometimes miss the zone or carry fractions.
    static func parse(_ iso: String?) -> Date? {
        guard let iso, !iso.isEmpty else { return nil }
        return fractional.date(from: iso) ?? zoned.date(from: iso) ?? zoned.date(from: iso + "Z")
    }

    /// Header label when the day changed since the previous row.
    static func separator(for item: TranscriptItem, after previous: TranscriptItem?) -> String? {
        guard let date = parse(item.createdAt) else { return nil }
        if let previous, let before = parse(previous.createdAt),
           key.string(from: before) == key.string(from: date) { return nil }
        let f = DateFormatter()
        f.locale = LanguageStore.shared.locale
        f.dateStyle = .medium
        f.doesRelativeDateFormatting = true
        return f.string(from: date)
    }
}
