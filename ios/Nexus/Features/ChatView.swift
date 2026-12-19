// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import UIKit
import UniformTypeIdentifiers

/// One chat: transcript + composer with live streaming, message queueing,
/// and human-in-the-loop prompts.
struct ChatView: View {
    let bot: Bot?
    /// nil → new chat; the session is created by the first POST /chat/stream.
    let sessionId: String?

    @Environment(ServerStore.self) private var servers
    @Environment(\.scenePhase) private var scenePhase

    @State private var resolvedSessionId: String?
    @State private var messages: [ChatMessage] = []
    @State private var title = ""
    @State private var input = ""
    @State private var streamingText = ""
    @State private var thinkingText = ""
    @State private var toolActivity: String?
    /// Most recent plan coming from the stream (live card); the history replaces it at the end of the turn.
    @State private var livePlan: PlanResult?
    @State private var streamingBot: String?
    @State private var isStreaming = false
    @State private var queuedMessages: [QueuedMessage] = []
    @State private var pendingRequest: PendingRequest?
    // Model picker: ids come from GET /routing (best-effort, fail-silent).
    // selectedModel = nil → server default; the "model" key is then omitted
    // from the chat body entirely (never "auto").
    @State private var models: [String] = []
    /// Catalog strategies (economy/balanced/…); "automatic" = selectedModel nil.
    @State private var strategies: [String] = []
    /// Models whose catalog advertises empty reasoning_levels (no reasoning).
    @State private var noReasoning: Set<String> = []
    /// Chat mode ("auto" | "plan") and reasoning ("auto"|off|low|medium|high|max).
    @State private var chatMode: String = "auto"
    /// Models per role in Plan mode (nil = Auto); `selectedModel` applies in Auto mode.
    @State private var planModel: String?
    @State private var executeModel: String?
    @State private var showMatrix = false
    @State private var reasoning: String = "auto"
    @State private var selectedModel: String?
    @State private var formValues: [String: String] = [:]
    @State private var error: String?
    @State private var contextSnap: ContextSnapshot?
    @State private var showContextCard = false
    /// False until the initial batch populate has been laid out AND the
    /// viewport has landed on the newest message — gates the reveal so the
    /// user never sees the top-of-transcript flash before the jump.
    @State private var initialSettled = false
    @State private var eventsTask: Task<Void, Never>?
    @State private var streamTask: Task<Void, Never>?
    @State private var autoScroll = true
    @State private var lastSentText = ""
    // Attachment staging: files picked here are uploaded to the vault when
    // the turn is sent, and the outgoing message references them by path.
    @State private var stagedAttachments: [StagedAttachment] = []
    /// Bytes for parts of the optimistic bubble that are still only
    /// staged locally (upload in flight) — keyed by the part's
    /// vaultPath as displayed. Images/audio/docs render straight from
    /// here until the server truth (real vault paths) replaces them.
    @State private var pendingLocalData: [String: Data] = [:]
    @State private var showCamera = false
    @State private var showLibrary = false
    @State private var showFileImporter = false
    @State private var attachmentUploading = false
    /// Composer text view height (grows with content, caps at max lines).
    @State private var composerHeight: CGFloat = 22
    /// The draft is being edited — drives the active ring on the capsule.
    @State private var composerFocused = false
    /// Message whose raw text is open in the selection sheet (copy part of it).
    @State private var selectionTarget: ChatMessage?
    /// Undo-last-turn confirmation.
    @State private var showUndoConfirm = false
    // Voice memo (hold-to-talk): the recorder is app-wide single-use but
    // the button lives in this composer.
    @StateObject private var recorder = VoiceMemoRecorder()

    // Scroll: the transcript is a full (non-lazy) VStack; these track
    // whether the viewport sits at the end (drives autoScroll and the
    // jump-to-bottom button) and carry the one-shot scroll after load.
    @State private var isAtBottom = true
    @State private var lastDistance: CGFloat = 0
    @State private var userScrolling = false
    @State private var settleUntil = Date.distantPast
    @State private var jumpingUntil = Date.distantPast
    @State private var initialScrollToken = 0

    // In-chat search (local, over the in-memory transcript).
    @State private var showSearch = false
    @State private var searchText = ""
    @State private var searchMatches: [Int] = []   // seqs, oldest → newest
    @State private var searchCursor = 0            // index into searchMatches
    @FocusState private var searchFocused: Bool

    // Clear context ("change the subject") confirmation.
    @State private var showClearConfirm = false

    struct QueuedMessage: Identifiable, Equatable {
        let id: String
        var text: String
    }

    private var effectiveSessionId: String? { resolvedSessionId ?? sessionId }

    var body: some View {
        VStack(spacing: 0) {
            transcript
            if !queuedMessages.isEmpty {
                queueStrip
            }
            if let pendingRequest {
                HitlSheet(request: pendingRequest) { answer in
                    respond(answer)
                } onCancel: {
                    Task { await cancelPrompt() }
                }
                .padding(8)
                .background(Theme.panel)
            }
            composer
        }
        .background(Theme.background)
        // Toast: any network/upload error must surface even when history is
        // already on screen — not only on a blank transcript.
        .overlay(alignment: .top) {
            if let error {
                ErrorBanner(message: error) { self.error = nil }
                    .padding(.horizontal, 12)
                    .padding(.top, 4)
                    .transition(.move(edge: .top).combined(with: .opacity))
            }
        }
        .animation(.easeInOut(duration: 0.25), value: error)
        .navigationTitle(title.isEmpty ? (bot?.name ?? L10n.tr("Conversa")) : title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if effectiveSessionId != nil || contextSnap != nil {
                ToolbarItem(placement: .topBarTrailing) {
                    Button { showContextCard = true } label: {
                        ContextRing(snapshot: contextSnap)
                    }
                    .buttonStyle(.plain)
                    .popover(isPresented: $showContextCard) {
                        ContextCard(snapshot: contextSnap)
                            .presentationCompactAdaptation(.popover)
                    }
                }
            }
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    toggleSearch()
                } label: {
                    Image(systemName: "magnifyingglass")
                }
                .accessibilityLabel("Buscar na conversa")
            }
            if let bot {
                ToolbarItem(placement: .topBarTrailing) {
                    NavigationLink(value: BotsView.BotHistory(bot: bot)) {
                        Image(systemName: "clock.arrow.circlepath")
                    }
                    .accessibilityLabel("Todas as conversas")
                }
            }
            // Clear context is a session-level action, not a bot-level one:
            // keep the eraser whenever a live session exists — even if the
            // bot roster failed to resolve (`bot(for:)` returns nil on an
            // empty roster) — and hide it on a brand-new chat (nothing to
            // clear; the session is created by the first send).
            if effectiveSessionId != nil {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showClearConfirm = true
                    } label: {
                        Image(systemName: "eraser")
                    }
                    .accessibilityLabel("Limpar contexto: arquiva esta conversa e começa outra")
                    .disabled(isStreaming)
                }
            }
            if isStreaming {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Parar") { stopStreaming() }
                        .foregroundStyle(.red)
                }
            }
        }
        .task {
            await initialLoad()
            startEventsChannel()
            // Best-effort model list for the picker — a routing failure
            // just degrades/hides the menu, it never blocks the chat.
            await loadRouting()
        }
        .onDisappear {
            eventsTask?.cancel()
            streamTask?.cancel()
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                Task { await resyncAfterBackground() }
            }
        }
        .confirmationDialog("Limpar o contexto?", isPresented: $showClearConfirm, titleVisibility: .visible) {
            Button("Limpar contexto", role: .destructive) {
                Task { await clearContext() }
            }
            Button("Cancelar", role: .cancel) {}
        } message: {
            Text("Esta conversa vai para o arquivo (restaurável no espaço do bot) e um contexto novo começa. O bot guarda um resumo na memória e ainda consegue recuperar detalhes quando precisar.")
        }
        .confirmationDialog("Desfazer o último turno?", isPresented: $showUndoConfirm, titleVisibility: .visible) {
            Button("Desfazer", role: .destructive) {
                Task { await undoLastTurn() }
            }
            Button("Cancelar", role: .cancel) {}
        } message: {
            Text("A última resposta e a sua mensagem serão removidas. Seu texto volta para o campo de digitação, para editar e reenviar.")
        }
        .sheet(item: $selectionTarget) { target in
            TextSelectionSheet(text: target.content.displayText)
        }
    }

    // MARK: - Model picker

    // MARK: - Composer options (model · reasoning · plan)

    private static let strategyLabels: [String: String] = [
        "economy": "Econômico", "balanced": "Balanceado",
        "performance": "Desempenho", "local": "Somente local",
    ]
    private static let reasoningLevels: [(id: String, label: String)] = [
        ("auto", "Auto"), ("off", "Desligado"), ("low", "Baixo"),
        ("medium", "Médio"), ("high", "Alto"), ("max", "Máximo"),
    ]

    private func dynTr(_ s: String) -> String { L10n.tr(String.LocalizationValue(stringLiteral: s)) }

    private var modelLabel: String {
        guard let m = selectedModel else { return L10n.tr("Auto") }
        if m.hasPrefix("strategy:") {
            let id = String(m.dropFirst("strategy:".count))
            return dynTr(Self.strategyLabels[id] ?? id)
        }
        return m
    }

    /// Same options as the web chat: model picker, reasoning and Plan.
    @ViewBuilder
    private var composerOptions: some View {
        HStack(spacing: 8) {
            if !models.isEmpty || !strategies.isEmpty {
                modelMenu
            }
            if selectedModel.map({ !noReasoning.contains($0) }) ?? true {
                reasoningMenu
            }
            Spacer(minLength: 8)
            planToggle
        }
        .font(.footnote)
    }

    @ViewBuilder
    private var modelMenu: some View {
        if chatMode == "plan" { matrixButton } else { autoModelMenu }
    }

    private func label(for v: String?) -> String {
        guard let v else { return L10n.tr("Auto") }
        if v.hasPrefix("strategy:") {
            let id = String(v.dropFirst("strategy:".count))
            return dynTr(Self.strategyLabels[id] ?? id)
        }
        return v
    }

    /// Options in the web picker's order: Auto, strategies, models.
    private var allOptions: [(value: String?, label: String)] {
        var out: [(String?, String)] = [(nil, L10n.tr("Auto"))]
        out += strategies.filter { $0 != "automatic" }.map { ("strategy:\($0)", label(for: "strategy:\($0)")) }
        out += models.map { ($0, $0) }
        return out
    }

    /// Plan mode: panel with one row per model and two columns (Plan · Execution).
    private var matrixButton: some View {
        Button { showMatrix = true } label: {
            HStack(spacing: 4) {
                Text("\(label(for: planModel)) → \(label(for: executeModel))")
                    .lineLimit(1).truncationMode(.tail).frame(maxWidth: 170)
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 9, weight: .semibold))
            }
            .chipStyle(active: planModel != nil || executeModel != nil)
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Modelos do plano e da execução")
        .popover(isPresented: $showMatrix) { matrixPanel.presentationCompactAdaptation(.popover) }
    }

    private var matrixPanel: some View {
        VStack(spacing: 0) {
            HStack {
                Spacer()
                Text(L10n.tr("Plano")).frame(width: 64)
                Text(L10n.tr("Execução")).frame(width: 64)
            }
            .font(.caption.weight(.semibold)).foregroundStyle(Theme.subtleText)
            .padding(.horizontal, 14).padding(.vertical, 8)
            Divider()
            ScrollView {
                VStack(spacing: 0) {
                    ForEach(Array(allOptions.enumerated()), id: \.offset) { _, o in
                        HStack {
                            Text(o.label).font(.footnote).lineLimit(1).truncationMode(.middle)
                            Spacer(minLength: 8)
                            matrixCell(on: planModel == o.value) { planModel = o.value; store("plan", o.value) }
                            matrixCell(on: executeModel == o.value) { executeModel = o.value; store("execute", o.value) }
                        }
                        .padding(.horizontal, 14).padding(.vertical, 2)
                    }
                }
            }
            .frame(maxHeight: 320)
        }
        .frame(width: 300)
        .padding(.bottom, 6)
    }

    private func matrixCell(on: Bool, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: on ? "largecircle.fill.circle" : "circle")
                .font(.title3).foregroundStyle(on ? Theme.accent : Theme.borderStrong)
                .frame(width: 64, height: 40)
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    private var autoModelMenu: some View {
        Menu {
            Button { selectModel(nil) } label: {
                if selectedModel == nil { Label(L10n.tr("Auto"), systemImage: "checkmark") }
                else { Text(L10n.tr("Auto")) }
            }
            if !strategies.isEmpty {
                Section("Estratégia") {
                    ForEach(strategies.filter { $0 != "automatic" }, id: \.self) { id in
                        let v = "strategy:\(id)"
                        Button { selectModel(v) } label: {
                            let t = dynTr(Self.strategyLabels[id] ?? id)
                            if selectedModel == v { Label(t, systemImage: "checkmark") } else { Text(t) }
                        }
                    }
                }
            }
            if !models.isEmpty {
                Section("Modelo") {
                    ForEach(models, id: \.self) { id in
                        Button { selectModel(id) } label: {
                            if selectedModel == id { Label(id, systemImage: "checkmark") } else { Text(id) }
                        }
                    }
                }
            }
        } label: {
            HStack(spacing: 4) {
                Text(modelLabel).lineLimit(1).truncationMode(.tail).frame(maxWidth: 120)
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 9, weight: .semibold))
            }
            .chipStyle(active: selectedModel != nil)
        }
        .accessibilityLabel("Modelo da conversa")
    }

    private var reasoningMenu: some View {
        Menu {
            ForEach(Self.reasoningLevels, id: \.id) { lvl in
                Button { selectReasoning(lvl.id) } label: {
                    if reasoning == lvl.id { Label(dynTr(lvl.label), systemImage: "checkmark") }
                    else { Text(dynTr(lvl.label)) }
                }
            }
        } label: {
            HStack(spacing: 4) {
                Image(systemName: "brain")
                if reasoning != "auto", let l = Self.reasoningLevels.first(where: { $0.id == reasoning }) {
                    Text(dynTr(l.label))
                }
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 9, weight: .semibold))
            }
            .chipStyle(active: reasoning != "auto")
        }
        .accessibilityLabel("Raciocínio")
    }

    /// A real toggle (drag or tap): the switch shape makes it
    /// obviously an on/off toggle, unlike a pill button.
    private var planToggle: some View {
        Toggle(isOn: Binding(
            get: { chatMode == "plan" },
            set: { setMode($0 ? "plan" : "auto") }
        )) {
            Text(L10n.tr("Plano")).font(.footnote.weight(.medium))
                .foregroundStyle(chatMode == "plan" ? Theme.accent : Theme.inkSecondary)
        }
        .toggleStyle(.switch)
        .tint(Theme.accent)
        .fixedSize()
        .accessibilityHint(L10n.tr("Liga ou desliga o modo plano"))
    }

    /// Seq of the most recent `plan` message (only it has Execute/Cancel).
    private var latestPlanSeq: Int? {
        messages.last { $0.role == "tool" && PlanResult.parse($0.content.displayText) != nil }?.seq
    }

    /// Approves the plan and fires ONE turn with mode=execute (per-turn flag).
    private func approvePlan(_ path: String, resume: Bool = false) async throws {
        guard let client = servers.client else { return }
        try await client.planAction("approve", path: path)
        let text = resume ? L10n.tr("Retome o plano de onde parou.") : L10n.tr("Execute o plano.")
        messages.append(ChatMessage(
            seq: (messages.last?.seq ?? 0) + 1, role: "user", content: .text(text),
            toolCalls: nil, toolCallId: nil, createdAt: nil, feedback: nil, pinned: nil, bot: nil))
        startStream(client: client, message: text, sessionId: effectiveSessionId,
                    model: selectedModel, modeOverride: "execute")
    }

    private func cancelPlan(_ path: String) async throws {
        guard let client = servers.client else { return }
        try await client.planAction("cancel", path: path)
    }

    private func setMode(_ m: String) {
        chatMode = m
        UserDefaults.standard.set(m, forKey: "chat.mode")
        if let sid = effectiveSessionId, let client = servers.client {
            Task { await client.setSessionMode(sessionId: sid, mode: m) }
        }
    }

    private func selectReasoning(_ r: String) {
        reasoning = r
        UserDefaults.standard.set(r, forKey: "chat.reasoning")
    }

    private func selectModel(_ id: String?) {
        selectedModel = id
        storeModel(id)
    }

    /// Per-server persistence: the app supports multiple paired servers,
    /// so the key embeds the active profile's id (`chat.model.<profile-id>`).
    private func modelKey(_ slot: String) -> String? {
        servers.active.map { "chat.model.\($0.id.uuidString)" + (slot.isEmpty ? "" : ".\(slot)") }
    }
    private var modelStorageKey: String? { modelKey("") }

    private func stored(_ slot: String) -> String? {
        modelKey(slot).flatMap { UserDefaults.standard.string(forKey: $0) }
    }
    private var storedModel: String? { stored("") }

    private func store(_ slot: String, _ value: String?) {
        guard let key = modelKey(slot) else { return }
        if let value { UserDefaults.standard.set(value, forKey: key) }
        else { UserDefaults.standard.removeObject(forKey: key) }
    }
    private func storeModel(_ value: String?) { store("", value) }

    /// Turn model: Plan/Execution have their own slot; Auto uses `selectedModel`.
    private func modelForTurn(_ mode: String) -> String? {
        mode == "plan" ? planModel : mode == "execute" ? executeModel : selectedModel
    }

    private func loadRouting() async {
        chatMode = UserDefaults.standard.string(forKey: "chat.mode") == "plan" ? "plan" : "auto"
        reasoning = UserDefaults.standard.string(forKey: "chat.reasoning") ?? "auto"
        guard let client = servers.client else { return }
        guard let cat = try? await client.modelCatalog() else { return }
        let items = cat.models ?? []
        models = items.map(\.name).filter { !$0.isEmpty }
        let broken = Set(cat.unconfigured ?? [])
        strategies = (cat.strategies ?? []).filter { !broken.contains($0) }
        noReasoning = Set(items.filter { $0.reasoningLevels?.isEmpty == true }.map(\.name))
        // Restores the saved choice only if this server still offers it.
        func offered(_ v: String) -> Bool {
            models.contains(v)
                || (v.hasPrefix("strategy:") && strategies.contains(String(v.dropFirst("strategy:".count))))
        }
        if let v = storedModel, offered(v) { selectedModel = v }
        // Plan/Execution without a saved choice inherit the gateway default (in memory only).
        planModel = stored("plan").flatMap { offered($0) ? $0 : nil } ?? items.first { $0.defaultPlan == true }?.name
        executeModel = stored("execute").flatMap { offered($0) ? $0 : nil } ?? items.first { $0.defaultExecute == true }?.name
    }

    // MARK: - Transcript

    private var transcript: some View {
        ScrollViewReader { proxy in
            VStack(spacing: 0) {
                if showSearch {
                    searchBar(proxy: proxy)
                }
                GeometryReader { viewport in
                    ZStack {
                        ScrollView {
                            // Spacing 0: each row carries its own gap, so
                            // consecutive same-sender messages can group
                            // tightly and day headers can breathe.
                            VStack(spacing: 0) {
                                ForEach(Array(displayMessages.enumerated()), id: \.element.seq) { index, message in
                                    let previous = index > 0 ? displayMessages[index - 1] : nil
                                    if !message.hasVisibleContent {
                                        // Assistant turn with only tool calls: no text,
                                        // no bubble (an empty actions footer used to appear). Keeps the id
                                        // so autoscroll keeps finding the last message.
                                        Color.clear.frame(height: 0).id(message.seq)
                                    } else {
                                    if let label = daySeparatorLabel(for: message, after: previous) {
                                        dayHeader(label)
                                    }
                                    if message.role == "tool", let plan = PlanResult.parse(message.content.displayText) {
                                        PlanCard(
                                            plan: plan,
                                            interactive: message.seq == latestPlanSeq && !isStreaming,
                                            working: message.seq == latestPlanSeq && isStreaming,
                                            onApprove: { path in try await approvePlan(path) },
                                            onCancel: { path in try await cancelPlan(path) },
                                            onResume: { path in try await approvePlan(path, resume: true) }
                                        )
                                        .padding(.top, rowGap(for: message, after: previous))
                                        .id(message.seq)
                                    } else {
                                    MessageBubble(
                                        message: message,
                                        highlight: highlightTerm,
                                        client: servers.client,
                                        localData: pendingLocalData,
                                        canFeedback: effectiveSessionId != nil,
                                        onFeedback: { value in setFeedback(seq: message.seq, value: value) },
                                        onPin: { setPin(seq: message.seq, pinned: !(message.pinned ?? false)) },
                                        onSelect: { selectionTarget = message }
                                    )
                                    .padding(.top, rowGap(for: message, after: previous))
                                    .id(message.seq)
                                    }
                                    }
                                }
                                if searchNoResults {
                                    Text("Nada encontrado")
                                        .font(.caption)
                                        .foregroundStyle(Theme.subtleText)
                                        .padding(.top, 40)
                                }
                                if !thinkingText.isEmpty {
                                    ThinkingBlock(text: thinkingText)
                                        .padding(.top, 10)
                                        .id("thinking")
                                }
                                if isStreaming {
                                    VStack(alignment: .leading, spacing: 6) {
                                        if let streamingBot {
                                            Badge(text: "@\(streamingBot)")
                                        }
                                        if streamingText.isEmpty {
                                            TypingDots()
                                        } else {
                                            MarkdownText(markdown: streamingText)
                                        }
                                    }
                                    .padding(12)
                                    // The live reply is a bot bubble like the
                                    // settled ones — full width, tailed, leading.
                                    .background(Theme.bubbleBot, in: MessageBubble.bubbleShape(isUser: false))
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .padding(.top, 10)
                                    .id("streaming")
                                }
                                if let livePlan {
                                    PlanCard(plan: livePlan, interactive: false, working: true,
                                             onApprove: { _ in }, onCancel: { _ in })
                                        .padding(.top, 10)
                                        .id("livePlan")
                                }
                                if let toolActivity {
                                    MessageBubble.toolChip(toolActivity)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .padding(.top, 10)
                                        .id("tool")
                                }
                                if showUndoRow {
                                    undoRow
                                        .padding(.top, 12)
                                        .id("undo")
                                }
                                Color.clear.frame(height: 1).id("chatEnd")
                            }
                            .padding(12)
                            .background(bottomSentinel)
                        }
                        .modifier(ScrollDistanceObserver(onChange: { distance in distanceChanged(distance, page: viewport.size.height) },
                                                         onUserScroll: { userScrolling = $0 }))
                        .overlay(alignment: .bottom) {
                            jumpToBottom(proxy: proxy)
                        }
                        // Hidden (but laid out, so heights are real) until
                        // the initial populate has been scrolled to the
                        // bottom — kills the open-at-top flash.
                        .opacity(initialSettled ? 1 : 0)
                        if !initialSettled {
                            ProgressView()
                        }
                    }
                    .coordinateSpace(name: "chatScroll")
                    .onPreferenceChange(ChatBottomKey.self) { bottomY in
                        // Distance between the transcript's bottom edge and
                        // the viewport bottom — small (≤64pt) means the user
                        // is at the end. Streaming only keeps the view pinned
                        // while this holds; scrolling up releases it.
                        if #available(iOS 18, *) { return }   // iOS 18+: onScrollGeometryChange (abaixo)
                        let distance = bottomY - viewport.size.height
                        distanceChanged(distance, page: viewport.size.height)
                    }
                    // The keyboard shrinks the scroll view without moving
                    // the offset — re-land on the bottom if we were there.
                    .onReceive(NotificationCenter.default.publisher(for: UIApplication.keyboardWillShowNotification)) { _ in
                        guard autoScroll, !showSearch else { return }
                        Task { @MainActor in
                            try? await Task.sleep(for: .seconds(0.3))
                            if autoScroll, let last = messages.last {
                                proxy.scrollTo(last.seq, anchor: .bottom)
                            }
                        }
                    }
                    .onChange(of: initialScrollToken) { _, _ in
                        // Explicit landing after the initial batch populate:
                        // every row of the (non-lazy) stack is realized, so
                        // the offset is computed against true heights.
                        if let last = messages.last {
                            proxy.scrollTo(last.seq, anchor: .bottom)
                        }
                    }
                    .onChange(of: messages.count) { _, _ in
                        if showSearch { computeSearchMatches() }
                        guard autoScroll else { return }
                        if isStreaming {
                            withAnimation { proxy.scrollTo("streaming", anchor: .bottom) }
                        } else if let last = messages.last {
                            withAnimation { proxy.scrollTo(last.seq, anchor: .bottom) }
                        }
                    }
                    .onChange(of: streamingText) { _, _ in
                        if autoScroll, isStreaming {
                            proxy.scrollTo("streaming", anchor: .bottom)
                        }
                    }
                    .onTapGesture { hideKeyboard() }
                }
            }
            // Grouped background: the bot bubble (secondary grouped)
            // is a raised card against it in both appearances — on the
            // default systemBackground the light-mode bubble was white
            // on white and invisible.
            .background(Theme.background)
        }
    }

    /// Slack (pt) to the end that still counts as "at the bottom" (button disappears, auto-scroll follows).
    private static let atBottomSlack: CGFloat = 120

    /// ScrollView measurement. During the button's animated scroll the
    /// intermediate readings (still far from the end) are ignored, otherwise the button reappears.
    private func distanceChanged(_ distance: CGFloat, page: CGFloat) {
        lastDistance = distance
        if Date() < jumpingUntil { return }
        if distance <= Self.atBottomSlack { updateAtBottom(true); return }
        // Tolerance: the button only appears after ~half a page scrolled up;
        // between the end slack and half a page it keeps the current state (hysteresis).
        guard distance >= page * 0.5 else { return }
        // Far from the end: only counts as "the user left the bottom" if they are touching the scroll
        // or the content isn't growing on its own (streaming/reload cause momentary jumps).
        if userScrolling || !(isStreaming || Date() < settleUntil) { updateAtBottom(false) }
    }

    private func updateAtBottom(_ atBottom: Bool) {
        if atBottom != isAtBottom {
            isAtBottom = atBottom
            autoScroll = atBottom
        }
    }

    /// Reports the content's bottom edge position in the scroll coordinate
    /// space (consumed by onPreferenceChange above).
    private var bottomSentinel: some View {
        GeometryReader { geo in
            Color.clear.preference(
                key: ChatBottomKey.self,
                value: geo.frame(in: .named("chatScroll")).maxY
            )
        }
    }

    /// Floating "go to end" button — visible whenever the viewport is away
    /// from the transcript's bottom.
    private func jumpToBottom(proxy: ScrollViewProxy) -> some View {
        Group {
            if !isAtBottom {
                Button {
                    withAnimation(.easeOut(duration: 0.25)) {
                        proxy.scrollTo("chatEnd", anchor: .bottom)
                    }
                    isAtBottom = true     // disappears right on tap
                    autoScroll = true
                    jumpingUntil = Date().addingTimeInterval(0.8)
                    Task { @MainActor in
                        try? await Task.sleep(for: .seconds(0.85))
                        jumpingUntil = .distantPast
                        updateAtBottom(lastDistance <= Self.atBottomSlack)   // confirm from the final state
                    }
                } label: {
                    Image(systemName: "chevron.down")
                        .font(.system(size: 15, weight: .bold))
                        .foregroundStyle(Theme.onPrimary)
                        .frame(width: 40, height: 40)
                        .background(Theme.accent, in: Circle())
                        .shadow(color: .black.opacity(0.25), radius: 6, y: 2)
                }
                .accessibilityLabel("Ir para a mensagem mais recente")
                .padding(.bottom, 10)
                .transition(.opacity.combined(with: .scale(scale: 0.8)))
            }
        }
        .animation(.easeInOut(duration: 0.2), value: isAtBottom)
    }

    private struct ChatBottomKey: PreferenceKey {
        static var defaultValue: CGFloat = 0
        static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
            value = nextValue()
        }
    }

    // MARK: - Day grouping + row gaps

    private enum DayFormat {
        /// Stable bucket per calendar day.
        static let key: DateFormatter = {
            let f = DateFormatter()
            f.dateFormat = "yyyy-MM-dd"
            return f
        }()
        /// "Today", "Yesterday", then the date — in the account language.
        /// Created on each use: follows the account language (LanguageStore).
        static func label() -> DateFormatter {
            let f = DateFormatter()
            f.locale = LanguageStore.shared.locale
            f.dateStyle = .medium
            f.doesRelativeDateFormatting = true
            return f
        }
    }

    /// Server timestamps are ISO strings, occasionally missing the zone
    /// suffix or carrying fractional seconds — the same tolerance Lenient
    /// applies at decode time.
    private static let isoZoned = ISO8601DateFormatter()
    private static let isoFractional: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    fileprivate static func parseDate(_ iso: String?) -> Date? {
        guard let iso, !iso.isEmpty else { return nil }
        return isoFractional.date(from: iso)
            ?? isoZoned.date(from: iso)
            ?? isoZoned.date(from: iso + "Z")
    }

    /// Stable identity for gap grouping: user vs a bot (or tool rows).
    fileprivate static func senderKey(_ message: ChatMessage) -> String {
        message.role == "user"
            ? "user"
            : (message.bot?.handle ?? message.bot?.name ?? "bot:\(message.role)")
    }

    /// Header label when the day changed since the previous row (or this
    /// is the first row with a known date). nil → no header; messages
    /// without a parseable timestamp stay in the previous group (optimistic
    /// bubbles carry no timestamp).
    private func daySeparatorLabel(for message: ChatMessage, after previous: ChatMessage?) -> String? {
        guard let date = ChatView.parseDate(message.createdAt) else { return nil }
        if let previous,
           let prevDate = ChatView.parseDate(previous.createdAt),
           DayFormat.key.string(from: prevDate) == DayFormat.key.string(from: date) {
            return nil
        }
        return DayFormat.label().string(from: date)
    }

    /// Vertical gap above a row: roomy across day boundaries and sender
    /// changes, tight when the same sender continues (grouped style).
    private func rowGap(for message: ChatMessage, after previous: ChatMessage?) -> CGFloat {
        guard let previous else { return 0 }
        if daySeparatorLabel(for: message, after: previous) != nil { return 14 }
        let senderChanged = ChatView.senderKey(previous) != ChatView.senderKey(message)
        let longPause: Bool = {
            guard let a = ChatView.parseDate(previous.createdAt),
                  let b = ChatView.parseDate(message.createdAt) else { return false }
            return b.timeIntervalSince(a) > 300
        }()
        return senderChanged || longPause ? 10 : 3
    }

    private func dayHeader(_ label: String) -> some View {
        Text(label)
            .font(.caption2.weight(.semibold))
            .foregroundStyle(Theme.subtleText)
            .padding(.horizontal, 10)
            .padding(.vertical, 4)
            .background(Theme.subtleText.opacity(0.08), in: Capsule())
            .frame(maxWidth: .infinity, alignment: .center)
            .padding(.top, 10)
    }

    // MARK: - In-chat search

    /// Messages actually rendered: unfiltered when no search is running;
    /// only the search hits (seqs preserved, so scrolling by id still
    /// works); empty when the query matched nothing.
    private var displayMessages: [ChatMessage] {
        guard showSearch, !searchQuery.isEmpty else { return messages }
        guard !searchMatches.isEmpty else { return [] }
        let hits = Set(searchMatches)
        return messages.filter { hits.contains($0.seq) }
    }

    private var searchQuery: String {
        searchText.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var searchNoResults: Bool {
        showSearch && !searchQuery.isEmpty && searchMatches.isEmpty
    }

    private var highlightTerm: String? {
        showSearch && !searchQuery.isEmpty ? searchQuery : nil
    }

    private func searchBar(proxy: ScrollViewProxy) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass")
                .font(.subheadline)
                .foregroundStyle(Theme.subtleText)
            TextField("Buscar na conversa", text: $searchText)
                .textFieldStyle(.plain)
                .focused($searchFocused)
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
                .submitLabel(.search)
                .onSubmit { stepSearch(+1, proxy: proxy) }
            if !searchQuery.isEmpty {
                Text(searchCounter)
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(Theme.subtleText)
                    .fixedSize()
            }
            Button {
                stepSearch(-1, proxy: proxy)
            } label: {
                Image(systemName: "chevron.up")
            }
            .disabled(searchMatches.isEmpty)
            Button {
                stepSearch(+1, proxy: proxy)
            } label: {
                Image(systemName: "chevron.down")
            }
            .disabled(searchMatches.isEmpty)
            Button {
                toggleSearch()
            } label: {
                Image(systemName: "xmark")
            }
            .accessibilityLabel("Fechar a busca")
        }
        .font(.subheadline)
        .foregroundStyle(Theme.subtleText)
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(Theme.panel)
        .onAppear { searchFocused = true }
        .onChange(of: searchText) { _, _ in
            computeSearchMatches()
            if let newest = searchMatches.last {
                withAnimation { proxy.scrollTo(newest, anchor: .center) }
            }
        }
    }

    private var searchCounter: String {
        searchMatches.isEmpty ? L10n.tr("Nada encontrado") : "\(searchCursor + 1)/\(searchMatches.count)"
    }

    private func toggleSearch() {
        withAnimation(.easeInOut(duration: 0.2)) { showSearch.toggle() }
        if showSearch {
            searchFocused = true
        } else {
            searchFocused = false
            clearSearch()
        }
    }

    /// Local filter over the in-memory transcript — case- and
    /// diacritic-insensitive. Cursor lands on the newest match.
    private func computeSearchMatches() {
        guard !searchQuery.isEmpty else {
            searchMatches = []
            searchCursor = 0
            return
        }
        searchMatches = messages
            .filter {
                $0.content.displayText.range(
                    of: searchQuery,
                    options: [.caseInsensitive, .diacriticInsensitive]
                ) != nil
            }
            .map(\.seq)
        searchCursor = searchMatches.isEmpty ? 0 : searchMatches.count - 1
    }

    private func stepSearch(_ direction: Int, proxy: ScrollViewProxy) {
        guard !searchMatches.isEmpty else { return }
        searchCursor = (searchCursor + direction + searchMatches.count) % searchMatches.count
        withAnimation { proxy.scrollTo(searchMatches[searchCursor], anchor: .center) }
    }

    private func clearSearch() {
        searchText = ""
        searchMatches = []
        searchCursor = 0
    }

    private var queueStrip: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(queuedMessages) { q in
                    HStack(spacing: 4) {
                        Image(systemName: "clock")
                            .font(.caption2)
                        Text(q.text)
                            .font(.caption)
                            .lineLimit(1)
                    }
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(Theme.accent.opacity(0.12), in: Capsule())
                }
            }
            .padding(.horizontal)
            .padding(.vertical, 4)
        }
        .frame(height: 32)
        .background(Theme.panel)
    }

    // MARK: - Composer

    private var composer: some View {
        VStack(spacing: 6) {
            if recorder.recording {
                RecordingIndicator(elapsed: recorder.elapsed)
                    .transition(.move(edge: .bottom).combined(with: .opacity))
            }
            if !stagedAttachments.isEmpty {
                stagedStrip
            }
            composerOptions
            composerCapsule
        }
        .padding(.horizontal)
        .padding(.vertical, 8)
        .background(.bar)
        .animation(.easeInOut(duration: 0.2), value: recorder.recording)
        .sheet(isPresented: $showCamera) {
            CameraPicker { data in
                stage(name: nil, data: data)
            } onCancel: {}
            .ignoresSafeArea()
        }
        .sheet(isPresented: $showLibrary) {
            PhotoLibraryPicker { medias in
                for media in medias {
                    stage(name: media.name, data: media.data)
                }
            } onOversized: { name in
                error = L10n.tr("\"\(name)\" é grande demais para anexar (limite ~300 MB).")
            } onCancel: {}
            .ignoresSafeArea()
        }
        .fileImporter(
            isPresented: $showFileImporter,
            allowedContentTypes: [.item],
            allowsMultipleSelection: true
        ) { result in
            handleFileSelection(result)
        }
    }

    /// Single-capsule input row: attach · draft · [mic | send]. One rounded
    /// surface replaces the old three loose elements; the draft is the
    /// flexible middle — it wraps and grows up to the composer's line cap.
    private var composerCapsule: some View {
        HStack(alignment: .bottom, spacing: 4) {
            attachMenu

            ComposerTextView(
                text: $input,
                placeholder: recorder.recording ? L10n.tr("Gravando…") : (isStreaming ? L10n.tr("Enfileirar uma mensagem…") : L10n.tr("Mensagem")),
                disabled: pendingRequest != nil || recorder.recording,
                onPasteAttachment: { pasteFromClipboard(menu: false) },
                onHeightChange: { composerHeight = $0 },
                onFocusChange: { composerFocused = $0 }
            )
            // maxWidth .infinity is what makes the draft wrap: without a
            // flexible width the text view reports its unwrapped-line ideal
            // width and pushes the whole row past the screen.
            .frame(maxWidth: .infinity, alignment: .leading)
            .frame(height: composerHeight)

            trailingSlot
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 21))
        .overlay {
            // Active ring while the draft is being edited.
            RoundedRectangle(cornerRadius: 21)
                .stroke(Theme.accent.opacity(composerFocused ? 0.4 : 0), lineWidth: 1)
        }
        .animation(.easeOut(duration: 0.18), value: composerHeight)
        .animation(.easeInOut(duration: 0.2), value: composerFocused)
        .animation(.easeInOut(duration: 0.2), value: composerHasContent)
    }

    /// The trailing slot swaps by draft state: mic (hold to talk) on an
    /// empty draft, send once there is something to send — or the queue
    /// marker while a turn streams. The states are mutually exclusive
    /// (the mic is disabled while content exists), so one slot serves
    /// both without growing the row.
    @ViewBuilder
    private var trailingSlot: some View {
        if composerHasContent || isStreaming {
            sendButton
                .transition(.scale(scale: 0.6, anchor: .trailing).combined(with: .opacity))
        } else {
            VoiceMemoButton(
                recorder: recorder,
                disabled: pendingRequest != nil || isStreaming || attachmentUploading,
                onSend: { name, data in sendVoiceMemo(name: name, data: data) }
            )
            .transition(.opacity)
        }
    }

    /// Send (or queue while streaming): filled accent circle, dimmed when
    /// there is nothing to send.
    private var sendButton: some View {
        Button {
            send()
        } label: {
            ZStack {
                Circle()
                    .fill(composerHasContent ? Theme.accent : Theme.subtleText.opacity(0.3))
                Image(systemName: isStreaming ? "plus" : "arrow.up")
                    .font(.system(size: 14, weight: .bold))
                    .foregroundStyle(.white)
            }
            .frame(width: 30, height: 30)
        }
        .disabled(!composerHasContent)
        .accessibilityLabel(isStreaming ? L10n.tr("Enfileirar mensagem") : L10n.tr("Enviar mensagem"))
    }

    private var attachMenu: some View {
        Menu {
            Button {
                showCamera = true
            } label: {
                Label("Tirar foto", systemImage: "camera")
            }
            Button {
                showLibrary = true
            } label: {
                Label("Fototeca", systemImage: "photo")
            }
            Button {
                pasteFromClipboard(menu: true)
            } label: {
                Label("Colar", systemImage: "doc.on.clipboard")
            }
            Button {
                showFileImporter = true
            } label: {
                Label("Arquivos…", systemImage: "folder")
            }
        } label: {
            Image(systemName: "paperclip")
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(Theme.subtleText)
                .frame(width: 26, height: 26)
                .contentShape(Rectangle())
        }
        .disabled(pendingRequest != nil || attachmentUploading)
        .accessibilityLabel("Anexar")
    }

    private var composerHasContent: Bool {
        !input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !stagedAttachments.isEmpty
    }

    /// Chips of files waiting to upload — thumbnail for images, icon for
    /// documents. Remove button un-stages the file.
    private var stagedStrip: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                if attachmentUploading {
                    ProgressView()
                    Text("Enviando…").font(.caption).foregroundStyle(Theme.subtleText)
                }
                ForEach(stagedAttachments) { staged in
                    HStack(spacing: 4) {
                        if let thumb = staged.thumbnail {
                            Image(uiImage: thumb)
                                .resizable()
                                .aspectRatio(contentMode: .fill)
                                .frame(width: 36, height: 36)
                                .clipShape(RoundedRectangle(cornerRadius: 8))
                        } else {
                            Image(systemName: staged.icon)
                                .font(.caption)
                        }
                        Text(staged.name)
                            .font(.caption)
                            .lineLimit(1)
                            .frame(maxWidth: 90)
                        Button {
                            stagedAttachments.removeAll { $0.id == staged.id }
                        } label: {
                            Image(systemName: "xmark")
                                .font(.caption2)
                                .foregroundStyle(Theme.subtleText)
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(6)
                    .background(Theme.accent.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
                }
            }
            .padding(.horizontal, 12)
        }
    }

    // MARK: - Data flow

    private func initialLoad() async {
        guard let client = servers.client, let sid = effectiveSessionId else {
            initialSettled = true
            return
        }
        do {
            let session = try await client.session(sid)
            messages = session.messages
            livePlan = nil
            if autoScroll { initialScrollToken += 1 }   // reloading swaps the rows: re-anchor at the end
            title = session.title
            error = nil
            Task { contextSnap = await client.contextSnapshot(sessionId: sid) }
            // The transcript is a static (non-lazy) VStack holding the whole
            // history: give it one layout pass so every row is realized,
            // then land the viewport explicitly on the newest message —
            // revealing the content only after the jump (no top-flash). The
            // old .defaultScrollAnchor(.bottom) estimated heights for rows
            // that hadn't been realized yet and opened on a blank viewport.
            try? await Task.sleep(for: .seconds(0.12))
            initialScrollToken += 1
            initialSettled = true
            if let pending = try await client.pendingRequest(sessionId: sid) {
                self.pendingRequest = pending
                seedFormValues(pending)
            }
            // A turn started on another surface (browser, extension) isn't
            // persisted until it settles — the snapshot above can't show it.
            // Attach to the live turn stream (which replays from the turn's
            // start) so cross-device progress appears immediately.
            if !isStreaming, let active = try? await client.activeTurn(sessionId: sid), active {
                attachTurnStream(client: client, sessionId: sid)
            }
        } catch {
            self.error = error.localizedDescription
            initialSettled = true
        }
    }

    // MARK: - Clear context

    /// "Change the subject": archive this conversation, continue on the
    /// fresh thread the server returns. One thread per bot — the pointer
    /// rotates, the old transcript stays searchable (history_recall) and
    /// restorable from the bot's workspace. The new session carries a
    /// summary of what was discussed, so the bot keeps the gist.
    private func clearContext() async {
        guard let client = servers.client, let sid = effectiveSessionId, !isStreaming else { return }
        do {
            let out = try await client.clearContext(id: sid)
            guard out.rotated else { return }
            // Rebind to the successor: new session id, empty transcript.
            // The events channel is bound to the old sid — restart it.
            eventsTask?.cancel()
            resolvedSessionId = out.sessionId
            messages = []
            queuedMessages = []
            pendingRequest = nil
            title = bot?.name ?? ""
            error = nil
            initialSettled = false
            startEventsChannel()
            await initialLoad()
        } catch {
            self.error = error.localizedDescription
        }
    }

    // MARK: - Undo last turn + message actions

    /// Same gating philosophy as the web's rollback-undo-row: only on a
    /// settled, non-empty, real session, and not while something else owns
    /// the turn (search filters the transcript, so it hides there too).
    private var showUndoRow: Bool {
        !isStreaming && !messages.isEmpty && effectiveSessionId != nil
            && pendingRequest == nil && !showSearch
    }

    private var undoRow: some View {
        Button {
            showUndoConfirm = true
        } label: {
            Label("Desfazer último turno", systemImage: "arrow.uturn.backward")
                .font(.footnote.weight(.medium))
                .foregroundStyle(Theme.subtleText)
                .padding(.horizontal, 14)
                .padding(.vertical, 7)
                .background(Theme.panel, in: Capsule())
                .overlay(Capsule().stroke(Theme.subtleText.opacity(0.25), lineWidth: 1))
        }
        .frame(maxWidth: .infinity, alignment: .center)
        .accessibilityLabel("Desfazer último turno")
    }

    /// Remove the trailing reply + last user message; the draft comes
    /// back in the composer for editing and resending.
    private func undoLastTurn() async {
        guard let client = servers.client, let sid = effectiveSessionId, !isStreaming else { return }
        do {
            let out = try await client.rollbackLastMessage(sessionId: sid)
            await refreshTranscript(sid)
            if let text = out.removedUserContent, !text.isEmpty {
                input = text
            }
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// Optimistic local update, then the PATCH; errors surface as the toast.
    private func setFeedback(seq: Int, value: String?) {
        guard let client = servers.client, let sid = effectiveSessionId else { return }
        if let idx = messages.firstIndex(where: { $0.seq == seq }) {
            messages[idx].feedback = value
        }
        Task {
            do {
                try await client.setMessageFeedback(sessionId: sid, seq: seq, value: value)
            } catch {
                self.error = error.localizedDescription
            }
        }
    }

    private func setPin(seq: Int, pinned: Bool) {
        guard let client = servers.client, let sid = effectiveSessionId else { return }
        if let idx = messages.firstIndex(where: { $0.seq == seq }) {
            messages[idx].pinned = pinned
        }
        Task {
            do {
                try await client.setMessagePin(sessionId: sid, seq: seq, pinned: pinned)
            } catch {
                self.error = error.localizedDescription
            }
        }
    }

    // MARK: - Attachment staging

    private func stage(name: String?, data: Data) {
        let staged = Staging.attachment(name: name ?? Staging.photoName(), data: data)
        stagedAttachments.append(staged)
    }

    /// A finished hold-to-talk take: stage the .m4a through the regular
    /// attachment flow and send immediately (input is guaranteed empty —
    /// the mic is disabled while the draft has content).
    private func sendVoiceMemo(name: String, data: Data) {
        guard !isStreaming else { return }
        stage(name: name, data: data)
        send()
    }
    private func pasteFromClipboard(menu: Bool) {
        let pasteboard = UIPasteboard.general
        var stagedAttachment = false
        // Screenshot / copied image → attachment. A mixed clipboard (image +
        // text) stages the image *and* keeps its text for the draft below.
        if let image = pasteboard.image, let data = image.jpegData(compressionQuality: 0.85) {
            stage(name: nil, data: data)
            stagedAttachment = true
        }
        // Videos / files copied in the Files app land as item providers.
        let providers = pasteboard.itemProviders.filter {
            $0.hasItemConformingToTypeIdentifier(UTType.movie.identifier) ||
            $0.hasItemConformingToTypeIdentifier(UTType.image.identifier)
        }
        if !providers.isEmpty {
            stagedAttachment = true
            Task {
                let medias = await PasteboardLoader.load(providers)
                await MainActor.run {
                    for media in medias {
                        stage(name: media.name, data: media.data)
                    }
                    if medias.count < providers.count {
                        error = L10n.tr("Alguns itens da área de transferência não puderam ser lidos.")
                    }
                }
            }
        }
        // Text: the menu always inserts it; a paste gesture only reaches
        // here when the clipboard also carried an attachment (which consumed
        // the stock insertion path), so the text still goes into the draft.
        if let text = pasteboard.string, !text.isEmpty, menu || stagedAttachment {
            input += (input.isEmpty ? "" : " ") + text
            return
        }
        if stagedAttachment { return }
        if menu {
            error = L10n.tr("A área de transferência está vazia.")
        }
    }

    private func handleFileSelection(_ result: Result<[URL], Error>) {
        guard case .success(let urls) = result else { return }
        for url in urls {
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            if let data = try? Data(contentsOf: url) {
                stage(name: url.lastPathComponent, data: data)
            }
        }
    }

    // MARK: - Send

    private func send() {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let client = servers.client, !isStreaming else { return }
        guard !text.isEmpty || !stagedAttachments.isEmpty else { return }
        let staged = stagedAttachments
        input = ""
        stagedAttachments = []

        // Optimistic user bubble (new chat: becomes seq 0; server truth
        // replaces it on done). With attachments, show a parts bubble —
        // vault paths are filled in server-side; 📎 names here are display
        // only.
        let optimisticSeq = (messages.last?.seq ?? 0) + 1
        let optimisticContent: MessageContent
        if staged.isEmpty {
            optimisticContent = .text(text)
        } else {
            var parts: [ContentPart] = text.isEmpty
                ? []
                : [ContentPart(kind: "text", vaultPath: nil, text: text)]
            parts += staged.map { s in
                ContentPart(kind: Staging.contentKind(mime: s.mimeType), vaultPath: s.name, text: nil)
            }
            optimisticContent = .parts(parts)
            // Rich rendering for the optimistic bubble: the parts carry
            // the staged names, so index the bytes by exactly those keys
            // (moved under the real vault paths as each upload lands).
            for s in staged {
                pendingLocalData[s.name] = s.data
            }
        }
        let optimistic = ChatMessage(
            seq: optimisticSeq,
            role: "user",
            content: optimisticContent,
            toolCalls: nil, toolCallId: nil, createdAt: nil,
            feedback: nil, pinned: nil, bot: nil
        )
        messages.append(optimistic)

        guard !staged.isEmpty else {
            startStream(client: client, message: text, sessionId: effectiveSessionId, model: selectedModel)
            return
        }
        attachmentUploading = true
        Task {
            var attachments: [ChatAttachment] = []
            var failure: String?
            for s in staged {
                do {
                    let path = try await client.uploadFile(data: s.data, filename: s.name, mimeType: s.mimeType)
                    attachments.append(ChatAttachment(vaultPath: path, mimeType: s.mimeType))
                    // Upgrade the optimistic bubble to real vault paths;
                    // staged bytes move under the new key so image /
                    // audio / document parts keep rendering instantly.
                    await MainActor.run {
                        pendingLocalData[path] = s.data
                        pendingLocalData.removeValue(forKey: s.name)
                        if let idx = messages.firstIndex(where: { $0.seq == optimisticSeq }),
                           case .parts(var parts) = messages[idx].content,
                           let i = parts.firstIndex(where: { $0.vaultPath == s.name }) {
                            parts[i].vaultPath = path
                            messages[idx].content = .parts(parts)
                        }
                    }
                } catch {
                    failure = error.localizedDescription
                    break
                }
            }
            await MainActor.run {
                attachmentUploading = false
                if let failure {
                    // Nothing leaked to the server — restore the draft.
                    self.error = failure
                    messages.removeAll { $0.seq == optimisticSeq }
                    pendingLocalData = [:]
                    input = text
                    stagedAttachments = staged
                    return
                }
                startStream(
                    client: client,
                    message: text,
                    attachments: attachments,
                    sessionId: effectiveSessionId,
                    model: selectedModel
                )
            }
        }
    }

    private func startStream(
        client: NexusClient,
        message: String,
        attachments: [ChatAttachment]? = nil,
        sessionId: String?,
        model: String? = nil,
        modeOverride: String? = nil
    ) {
        isStreaming = true
        livePlan = nil
        streamingText = ""
        thinkingText = ""
        toolActivity = nil
        streamingBot = nil
        lastSentText = message
        streamTask = Task {
            do {
                for try await event in client.chatStream(
                    sessionId: sessionId, message: message, attachments: attachments,
                    projectId: bot.map(\.id), model: modelForTurn(modeOverride ?? chatMode),
                    mode: modeOverride ?? chatMode, reasoning: reasoning == "auto" ? nil : reasoning
                ) {
                    await MainActor.run { handle(event) }
                }
                // Server closed the stream — settle whatever we have.
                await MainActor.run { settleStream() }
            } catch {
                await MainActor.run {
                    self.error = error.localizedDescription
                    settleStream()
                }
            }
        }
    }

    /// Attach to the running turn's stream — used after a queued ack (the
    /// injection + chained reply flow there) and after backgrounding.
    private func attachTurnStream(client: NexusClient, sessionId: String) {
        isStreaming = true
        streamTask = Task {
            do {
                for try await event in client.turnStream(sessionId: sessionId) {
                    await MainActor.run { handle(event) }
                }
                await MainActor.run { settleStream() }
            } catch {
                await MainActor.run { settleStream() }
            }
        }
    }

    @MainActor
    private func handle(_ event: ChatStreamEvent) {
        switch event {
        case .delta(let text):
            streamingText += text
        case .thinking(let text):
            thinkingText += text
        case .tool(let name, let preview, let result):
            if name == "plan", let result, let plan = PlanResult.parse(result) { livePlan = plan }
            var line = name ?? "tool"
            if let preview { line += " · " + String(preview.prefix(60)) }
            toolActivity = line
        case .done(let payload):
            if let sid = payload.sessionId { resolvedSessionId = sid }
            settleStream(reply: payload.reply ?? streamingText)
        case .error(let err):
            self.error = err.detail ?? L10n.tr("O turno falhou.")
            settleStream()
        case .limitReached:
            self.error = L10n.tr("Limite de contexto atingido. Limpe o contexto desta conversa.")
        case .reconnecting:
            toolActivity = L10n.tr("reconectando…")
        case .queued(let qid):
            // This POST was accepted into the running turn's queue — attach
            // to the turn stream to watch the injection + chained reply.
            queuedMessages.append(QueuedMessage(id: qid, text: lastSentText))
            settleStream()
            if let sid = effectiveSessionId, let client = servers.client {
                attachTurnStream(client: client, sessionId: sid)
            }
        case .userEnqueued(let q):
            if let qid = q.qid, let text = q.text {
                queuedMessages.append(QueuedMessage(id: qid, text: text))
            }
        case .userInjected(let q):
            if let qid = q.qid {
                queuedMessages.removeAll(where: { $0.id == qid })
            }
        case .queueRemoved(let qid):
            queuedMessages.removeAll(where: { $0.id == qid })
        case .turnSettled:
            settleStream()
        case .turnBot(let name):
            if let name { streamingBot = name }
        case .context(let snap):
            contextSnap = snap
        case .unknown:
            break
        }
    }

    @MainActor
    private func settleStream(reply: String? = nil) {
        let finalText = reply ?? streamingText
        if !finalText.isEmpty {
            messages.append(ChatMessage(
                seq: (messages.last?.seq ?? 0) + 1,
                role: "assistant",
                content: .text(finalText),
                toolCalls: nil, toolCallId: nil, createdAt: nil,
                feedback: nil, pinned: nil,
                bot: streamingBot.map { BotAttribution(id: nil, name: $0, handle: $0) }
            ))
        }
        streamingText = ""
        thinkingText = ""
        toolActivity = nil
        streamingBot = nil
        isStreaming = false
        settleUntil = Date().addingTimeInterval(1.5)   // history reload swaps the rows
        // Pull authoritative history in the background (titles, attribution).
        if let sid = resolvedSessionId ?? sessionId {
            Task {
                await refreshTranscript(sid)
                if let client = servers.client { contextSnap = await client.contextSnapshot(sessionId: sid) }
            }
        }
    }

    private func refreshTranscript(_ sid: String) async {
        guard let client = servers.client else { return }
        if let session = try? await client.session(sid) {
            messages = session.messages
            title = session.title
            // Server truth replaces the optimistic bubble — the staged
            // bytes are no longer referenced by any part.
            pendingLocalData = [:]
        }
    }

    private func stopStreaming() {
        streamTask?.cancel()
        isStreaming = false
        if let sid = effectiveSessionId, let client = servers.client {
            Task { try? await client.cancelTurn(sessionId: sid) }
        }
        settleStream()
    }

    private func resyncAfterBackground() async {
        guard let client = servers.client, let sid = effectiveSessionId else { return }
        await refreshTranscript(sid)
        // Re-attach to a turn that survived backgrounding.
        if let active = try? await client.activeTurn(sessionId: sid), active, !isStreaming {
            isStreaming = true
            streamTask = Task {
                do {
                    for try await event in client.turnStream(sessionId: sid) {
                        await MainActor.run { handle(event) }
                    }
                    await MainActor.run { settleStream() }
                } catch {
                    await MainActor.run { settleStream() }
                }
            }
        }
    }

    // MARK: - Session events channel (HITL + queue)

    private func startEventsChannel() {
        guard let client = servers.client, let sid = effectiveSessionId else { return }
        eventsTask = Task {
            // Reconnect loop: SSE dies on network hiccups; server keeps state.
            while !Task.isCancelled {
                do {
                    for try await ev in client.sessionEvents(sessionId: sid) {
                        if Task.isCancelled { break }
                        await MainActor.run { handleSessionEvent(ev) }
                    }
                } catch {
                    // Not connected or transient — retry with backoff.
                }
                if Task.isCancelled { break }
                try? await Task.sleep(for: .seconds(3))
            }
        }
    }

    @MainActor
    private func handleSessionEvent(_ ev: SSEEvent) {
        switch ev.event ?? "" {
        case "user_request", "user_request_auto":
            Task {
                if let pending = try? await servers.client?.pendingRequest(sessionId: effectiveSessionId ?? "") {
                    self.pendingRequest = pending
                    seedFormValues(pending)
                }
            }
        case "user_request_cancelled":
            pendingRequest = nil
        case "user_request_answered":
            // Answered on another surface (web, extension): the card disappears here too.
            if let data = ev.data.data(using: .utf8),
               let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let rid = obj["request_id"] as? String {
                if pendingRequest?.requestId == rid { pendingRequest = nil }
            } else {
                pendingRequest = nil
            }
        case "user_enqueued":
            if case .userEnqueued(let q) = ChatStreamEvent.decode(event: ev.event, data: ev.data),
               let qid = q.qid, let text = q.text, !queuedMessages.contains(where: { $0.id == qid }) {
                queuedMessages.append(QueuedMessage(id: qid, text: text))
            }
        case "user_injected":
            if case .userInjected(let q) = ChatStreamEvent.decode(event: ev.event, data: ev.data), let qid = q.qid {
                queuedMessages.removeAll(where: { $0.id == qid })
            }
        case "queue_removed":
            if case .queueRemoved(let qid) = ChatStreamEvent.decode(event: ev.event, data: ev.data) {
                queuedMessages.removeAll(where: { $0.id == qid })
            }
        case "turn_started":
            // Turn kicked off on another surface (browser, extension) while
            // this screen is open — attach to its stream to follow live.
            if !isStreaming, let client = servers.client, let sid = effectiveSessionId {
                attachTurnStream(client: client, sessionId: sid)
            }
        case "turn_settled":
            // A turn that ran elsewhere finished — settle any attached view
            // and pull the authoritative transcript from the server.
            if isStreaming { settleStream() }
            if let sid = effectiveSessionId {
                Task { await refreshTranscript(sid) }
            }
        default:
            break
        }
    }

    // MARK: - HITL

    private func seedFormValues(_ request: PendingRequest) {
        formValues = [:]
        if let fields = request.form?.fields {
            for field in fields {
                formValues[field.name] = field.choices?.first ?? ""
            }
        }
    }

    private func respond(_ answer: String) {
        guard let sid = effectiveSessionId, let request = pendingRequest else { return }
        pendingRequest = nil
        Task {
            try? await servers.client?.respond(sessionId: sid, requestId: request.requestId, answer: answer)
        }
    }

    private func cancelPrompt() async {
        guard let sid = effectiveSessionId, let request = pendingRequest, let client = servers.client else { return }
        pendingRequest = nil
        try? await client.hitlCancel(sessionId: sid, requestId: request.requestId)
    }
}

// MARK: - Bubbles

struct MessageBubble: View {
    let message: ChatMessage
    /// Search term to highlight inside the bubble, if a search is active.
    var highlight: String? = nil
    /// Authenticated client for fetching attachment parts (nil → parts
    /// fall back to the 📎 text line).
    var client: NexusClient? = nil
    /// Staged bytes for optimistic parts, keyed by the part's vaultPath
    /// as displayed — lets image/audio/document parts render before the
    /// upload has even reached the vault.
    var localData: [String: Data] = [:]
    /// Web-parity footer gates + callbacks (defaults keep the view usable
    /// unwired). Feedback value is the server's "up"/"down"; nil clears.
    var canFeedback: Bool = false
    var onFeedback: ((String?) -> Void)? = nil
    var onPin: (() -> Void)? = nil
    var onSelect: (() -> Void)? = nil

    @State private var copied = false
    @State private var sharing = false

    // TTS availability/playback state lives on the shared speaker; being
    // observed here is what re-hides the Speak item the moment a server
    // without TTS is detected.
    @ObservedObject private var tts = TTSSpeaker.shared

    private var isUser: Bool { message.role == "user" }

    /// Chat-bubble geometry: 18pt corners with a 6pt "tail" on the
    /// sender's side — what makes a row read as a bubble, not a slab.
    fileprivate static func bubbleShape(isUser: Bool) -> UnevenRoundedRectangle {
        UnevenRoundedRectangle(
            topLeadingRadius: 18,
            bottomLeadingRadius: isUser ? 18 : 6,
            bottomTrailingRadius: isUser ? 6 : 18,
            topTrailingRadius: 18
        )
    }

    /// Discrete system-activity chip — the live tool line and historical
    /// tool rows share the look.
    fileprivate static func toolChip(_ text: String) -> some View {
        HStack(spacing: 6) {
            Image(systemName: "wrench.and.screwdriver")
                .font(.caption2)
            Text(text)
                .font(.caption)
                .lineLimit(1)
                .truncationMode(.tail)
        }
        .foregroundStyle(Theme.subtleText)
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .background(Theme.subtleText.opacity(0.08), in: Capsule())
    }

    private var speakable: Bool {
        !isUser && message.role != "tool" && !message.content.displayText.isEmpty
    }
    private var speakKey: String { "\(message.seq)" }

    /// User bubbles are plain text; highlight by wrapping in an
    /// AttributedString when a search term is active.
    private var userText: Text {
        let raw = message.content.displayText
        guard let highlight else { return Text(raw) }
        return Text(MarkdownText.applyingHighlight(highlight, to: AttributedString(raw)))
    }

    var body: some View {
        VStack(alignment: isUser ? .trailing : .leading, spacing: 4) {
            if let bot = message.bot {
                Badge(text: "@\(bot.handle ?? bot.name ?? "bot")")
            }
            if message.role == "tool" {
                MessageBubble.toolChip(String(message.content.displayText.prefix(80)))
                    .frame(maxWidth: .infinity, alignment: .leading)
            } else if case .parts(let parts) = message.content,
                      parts.contains(where: { $0.renderKind != "text" }) {
                partsBubble(parts)
            } else {
                textBubble
            }
        }
        .sheet(isPresented: $sharing) { ActivityShareSheet(items: [message.content.displayText]) }
        .contextMenu {
            Button {
                MarkdownClipboard.copy(message.content.displayText)
                UINotificationFeedbackGenerator().notificationOccurred(.success)
            } label: {
                Label("Copiar", systemImage: "doc.on.doc")
            }
            if speakable, !tts.unavailable {
                Button {
                    tts.toggle(
                        key: speakKey,
                        text: message.content.displayText,
                        client: client
                    )
                } label: {
                    if tts.speakingKey == speakKey {
                        Label("Parar", systemImage: "stop.circle.fill")
                    } else {
                        Label("Ouvir", systemImage: "speaker.wave.2")
                    }
                }
            }
            Button {
                onSelect?()
            } label: {
                Label("Selecionar texto", systemImage: "character.cursor.ibeam")
            }
            // Future message actions plug in here.
        }
    }

    // MARK: - Text bubble + action footer

    /// Text bubble — assistant messages carry the web-parity action
    /// footer inside the card.
    private var textBubble: some View {
        VStack(alignment: .leading, spacing: 8) {
            (isUser
                ? AnyView(userText)
                : AnyView(MarkdownText(markdown: message.content.displayText, highlight: highlight)))
            if !isUser { actionFooter }
        }
        .padding(12)
        // Background hugs the content row (full width); the row aligns
        // it to the sender's side.
        .background(isUser ? Theme.bubbleUser : Theme.bubbleBot, in: Self.bubbleShape(isUser: isUser))
        .frame(maxWidth: .infinity, alignment: isUser ? .trailing : .leading)
    }

    /// Web `.asst-footer` parity: pin · thumbs · speak · select · copy —
    /// small right-aligned icons under a hairline divider, inside the
    /// bubble.
    @ViewBuilder
    private var actionFooter: some View {
        HStack(spacing: 2) {
            Spacer(minLength: 0)
            if canFeedback {
                footerButton(
                    icon: message.pinned == true ? "pin.fill" : "pin",
                    active: message.pinned == true,
                    action: { onPin?() }
                )
                .accessibilityLabel(message.pinned == true ? L10n.tr("Desafixar mensagem") : L10n.tr("Fixar mensagem"))
                footerButton(
                    icon: message.feedback == "up" ? "hand.thumbsup.fill" : "hand.thumbsup",
                    active: message.feedback == "up",
                    action: { onFeedback?(message.feedback == "up" ? nil : "up") }
                )
                .accessibilityLabel("Boa resposta")
                footerButton(
                    icon: message.feedback == "down" ? "hand.thumbsdown.fill" : "hand.thumbsdown",
                    active: message.feedback == "down",
                    action: { onFeedback?(message.feedback == "down" ? nil : "down") }
                )
                .accessibilityLabel("Resposta ruim")
            }
            if speakable, !tts.unavailable {
                footerButton(
                    icon: tts.speakingKey == speakKey ? "stop.circle.fill" : "speaker.wave.2",
                    active: tts.speakingKey == speakKey,
                    action: { tts.toggle(key: speakKey, text: message.content.displayText, client: client) }
                )
                .accessibilityLabel(tts.speakingKey == speakKey ? L10n.tr("Parar a leitura") : L10n.tr("Ouvir a mensagem"))
            }
            footerButton(icon: "character.cursor.ibeam", active: false, action: { onSelect?() })
                .accessibilityLabel("Selecionar texto")
            footerButton(icon: "square.and.arrow.up", active: false, action: { sharing = true })
                .accessibilityLabel(Text("Compartilhar"))
            footerButton(
                icon: copied ? "checkmark" : "doc.on.doc",
                active: copied,
                action: { copyMessage() }
            )
            .accessibilityLabel(copied ? L10n.tr("Copiado") : L10n.tr("Copiar mensagem"))
        }
        .padding(.top, 7)
        .overlay(alignment: .top) {
            Rectangle()
                .fill(Theme.subtleText.opacity(0.15))
                .frame(height: 0.5)
        }
    }

    private func footerButton(icon: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: icon)
                .font(.system(size: 13, weight: .medium))
                .foregroundStyle(active ? Theme.accent : Theme.subtleText)
                .padding(5)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func copyMessage() {
        MarkdownClipboard.copy(message.content.displayText)
        UINotificationFeedbackGenerator().notificationOccurred(.success)
        copied = true
        Task {
            try? await Task.sleep(for: .seconds(1.2))
            copied = false
        }
    }

    // MARK: Parts rendering

    /// Multipart bubble: text segments render exactly as a text bubble
    /// would; image parts show inline, audio parts get a player, and
    /// documents a share chip — all inside the same bubble background.
    /// Unknown kinds keep the "📎 <path>" fallback line.
    private func partsBubble(_ parts: [ContentPart]) -> some View {
        VStack(alignment: isUser ? .trailing : .leading, spacing: 10) {
            ForEach(Array(parts.enumerated()), id: \.offset) { _, part in
                partSurface(part)
            }
            if !isUser { actionFooter }
        }
        .padding(12)
        .background(isUser ? Theme.bubbleUser : Theme.bubbleBot, in: Self.bubbleShape(isUser: isUser))
        .frame(maxWidth: .infinity, alignment: isUser ? .trailing : .leading)
    }

    @ViewBuilder
    private func partSurface(_ part: ContentPart) -> some View {
        let staged = part.vaultPath.flatMap { localData[$0] }
        switch part.renderKind {
        case "text":
            partText(part)
        case "image":
            ImagePartView(part: part, client: client, localData: staged)
        case "audio":
            AudioPartView(part: part, client: client, localData: staged)
        case "document":
            DocumentPartView(part: part, client: client, localData: staged)
        default:
            Text(part.text ?? "📎 \(part.vaultPath ?? part.kind)")
                .font(.callout)
                .foregroundStyle(Theme.subtleText)
        }
    }

    /// One text segment of a multipart message — same rendering rules
    /// as a single-part bubble (user → plain text, bot → markdown).
    @ViewBuilder
    private func partText(_ part: ContentPart) -> some View {
        let raw = part.text ?? ""
        if isUser {
            let attr = highlight.map {
                MarkdownText.applyingHighlight($0, to: AttributedString(raw))
            } ?? AttributedString(raw)
            Text(attr)
        } else {
            MarkdownText(markdown: raw, highlight: highlight)
        }
    }
}

struct ThinkingBlock: View {
    let text: String
    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "brain")
                .font(.caption)
                .foregroundStyle(Theme.subtleText)
            Text(String(text.prefix(600)))
                .font(.caption.italic())
                .foregroundStyle(Theme.subtleText)
                .lineLimit(6)
        }
        .padding(10)
        .background(Theme.subtleText.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
    }
}

struct TypingDots: View {
    @State private var phase = false
    var body: some View {
        HStack(spacing: 4) {
            ForEach(0..<3, id: \.self) { i in
                Circle()
                    .frame(width: 6, height: 6)
                    .foregroundStyle(Theme.subtleText)
                    .opacity(phase ? 1 : 0.3)
                    .animation(.easeInOut(duration: 0.6).repeatForever().delay(Double(i) * 0.2), value: phase)
            }
        }
        .onAppear { phase = true }
    }
}

// MARK: - Text selection sheet

/// The full raw text of a message in a non-editable, selectable text view:
/// native selection handles + system copy for picking part of the text,
/// "Copiar tudo" in the header for the whole thing.
struct TextSelectionSheet: View {
    let text: String

    @Environment(\.dismiss) private var dismiss
    @State private var copiedAll = false

    var body: some View {
        NavigationStack {
            SelectableTextView(text: text)
                .padding(.horizontal, 12)
                .navigationTitle("Selecionar texto")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        Button("Concluir") { dismiss() }
                    }
                    ToolbarItem(placement: .topBarTrailing) {
                        Button {
                            MarkdownClipboard.copy(text)
                            UINotificationFeedbackGenerator().notificationOccurred(.success)
                            copiedAll = true
                            Task {
                                try? await Task.sleep(for: .seconds(1.2))
                                copiedAll = false
                            }
                        } label: {
                            Label(
                                copiedAll ? L10n.tr("Copiado") : L10n.tr("Copiar tudo"),
                                systemImage: copiedAll ? "checkmark" : "doc.on.doc"
                            )
                        }
                        .accessibilityLabel("Copiar a mensagem inteira")
                    }
                }
        }
        .presentationDetents([.medium, .large])
    }
}

/// UITextView wrapped for selection-only display: `isEditable = false`
/// keeps it read-only while `isSelectable = true` gives native selection
/// handles and the system copy callout.
struct SelectableTextView: UIViewRepresentable {
    let text: String

    func makeUIView(context: Context) -> UITextView {
        let tv = UITextView()
        tv.text = text
        tv.font = .systemFont(ofSize: 16)
        tv.isEditable = false
        tv.isSelectable = true
        tv.backgroundColor = .clear
        return tv
    }

    func updateUIView(_ uiView: UITextView, context: Context) {
        if uiView.text != text { uiView.text = text }
    }
}

// MARK: - HITL prompt surfaces

/// confirm / choice / text / form — the ask_user kinds.
struct HitlSheet: View {
    let request: PendingRequest
    var onAnswer: (String) -> Void
    var onCancel: () -> Void

    @State private var textAnswer = ""
    @State private var choice: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(request.prompt, systemImage: "question.circle.fill")
                .font(.subheadline.weight(.semibold))
                .frame(maxWidth: .infinity, alignment: .leading)

            switch request.kind {
            case "confirm":
                HStack {
                    ForEach(["yes", "no"], id: \.self) { answer in
                        Button(answer == "yes" ? L10n.tr("Sim") : L10n.tr("Não")) {
                            onAnswer(answer)
                        }
                        .buttonStyle(.bordered)
                        .tint(answer == "yes" ? Theme.accent : Theme.subtleText)
                    }
                    Spacer()
                }
            case "choice":
                FlowChoices(choices: request.choices ?? []) { picked in
                    onAnswer(picked)
                }
            case "form":
                FormFields(request: request) { dict in
                    if let data = try? JSONSerialization.data(withJSONObject: dict),
                       let json = String(data: data, encoding: .utf8) {
                        onAnswer(json)
                    }
                }
            default: // "text" and anything unknown
                TextField("Digite sua resposta…", text: $textAnswer, axis: .vertical)
                    .lineLimit(1...4)
                    .padding(8)
                    .background(Theme.background, in: RoundedRectangle(cornerRadius: 8))
                    .onSubmit { submitText() }
                HStack {
                    Button("Enviar") { submitText() }
                        .buttonStyle(.borderedProminent)
                        .disabled(textAnswer.isEmpty)
                    Spacer()
                }
            }

            Button("Dispensar", role: .destructive) { onCancel() }
                .font(.caption)
        }
    }

    private func submitText() {
        guard !textAnswer.isEmpty else { return }
        onAnswer(textAnswer)
    }
}

struct FlowChoices: View {
    let choices: [String]
    let onPick: (String) -> Void

    var body: some View {
        FlowLayout(spacing: 6) {
            ForEach(choices, id: \.self) { choice in
                Button(choice) { onPick(choice) }
                    .font(.subheadline)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                    .background(Theme.accent.opacity(0.14), in: Capsule())
            }
        }
    }
}

struct FormFields: View {
    let request: PendingRequest
    let onSubmit: ([String: Any]) -> Void

    @State private var values: [String: String] = [:]

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let title = request.form?.title {
                Text(title).font(.subheadline.weight(.semibold))
            }
            ForEach(request.form?.fields ?? []) { field in
                VStack(alignment: .leading, spacing: 3) {
                    Text(field.label ?? field.name)
                        .font(.caption.weight(.medium))
                    fieldEditor(field)
                }
            }
            Button("Enviar") {
                var out: [String: Any] = [:]
                for field in request.form?.fields ?? [] {
                    let raw = values[field.name] ?? field.choices?.first ?? field.default ?? ""
                    out[field.name] = coerce(raw, field)
                }
                onSubmit(out)
            }
            .buttonStyle(.borderedProminent)
        }
        .onAppear {
            for field in request.form?.fields ?? [] {
                values[field.name] = field.choices?.first ?? field.default ?? ""
            }
        }
    }

    @ViewBuilder
    private func fieldEditor(_ field: FormField) -> some View {
        switch field.kind {
        case "select":
            Picker("", selection: Binding(
                get: { values[field.name] ?? "" },
                set: { values[field.name] = $0 }
            )) {
                ForEach(field.choices ?? [], id: \.self) { Text($0).tag($0) }
            }
            .pickerStyle(.menu)
        case "boolean":
            Toggle("", isOn: Binding(
                get: { (values[field.name] ?? "false") == "true" },
                set: { values[field.name] = $0 ? "true" : "false" }
            ))
            .labelsHidden()
        case "textarea":
            TextField(field.placeholder ?? "", text: Binding(
                get: { values[field.name] ?? "" },
                set: { values[field.name] = $0 }
            ), axis: .vertical)
            .lineLimit(3...6)
        default:
            SecureFieldOrPlain(placeholder: field.placeholder ?? "", text: Binding(
                get: { values[field.name] ?? "" },
                set: { values[field.name] = $0 }
            ), secret: field.secret == true)
            .autocorrectionDisabled()
            .textInputAutocapitalization(.never)
        }
    }

    private func coerce(_ raw: String, _ field: FormField) -> Any {
        switch field.kind {
        case "number": return Double(raw) ?? 0
        case "boolean": return raw == "true"
        default: return raw
        }
    }
}

struct SecureFieldOrPlain: View {
    let placeholder: String
    @Binding var text: String
    let secret: Bool

    var body: some View {
        if secret {
            SecureField(placeholder, text: $text)
        } else {
            TextField(placeholder, text: $text)
        }
    }
}

/// Simple wrapping layout for choice chips.
struct FlowLayout: Layout {
    var spacing: CGFloat = 8

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? 320
        var x: CGFloat = 0, y: CGFloat = 0, rowHeight: CGFloat = 0
        for sub in subviews {
            let size = sub.sizeThatFits(.unspecified)
            if x + size.width > width, x > 0 {
                x = 0
                y += rowHeight + spacing
                rowHeight = 0
            }
            x += size.width + spacing
            rowHeight = max(rowHeight, size.height)
        }
        return CGSize(width: width, height: y + rowHeight)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX, y = bounds.minY, rowHeight: CGFloat = 0
        for sub in subviews {
            let size = sub.sizeThatFits(.unspecified)
            if x + size.width > bounds.maxX, x > bounds.minX {
                x = bounds.minX
                y += rowHeight + spacing
                rowHeight = 0
            }
            sub.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(size))
            x += size.width + spacing
            rowHeight = max(rowHeight, size.height)
        }
    }
}

extension View {
    func hideKeyboard() {
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
    }
}


private extension View {
    /// Composer pill (model · reasoning · Plan); accented when active.
    func chipStyle(active: Bool) -> some View {
        self.padding(.horizontal, 12).frame(minHeight: 34)
            .foregroundStyle(active ? Theme.accent : Theme.ink)
            .background(active ? Theme.accent.opacity(0.12) : Theme.panel, in: Capsule())
            .overlay(Capsule().stroke(active ? Theme.accent.opacity(0.6) : Theme.borderStrong, lineWidth: 1))
            .contentShape(Capsule())
    }
}


/// Distance (pt) between the end of the content and the visible bottom edge, measured by the
/// ScrollView itself (iOS 18+) — more reliable than the preference sentinel.
private struct ScrollDistanceObserver: ViewModifier {
    let onChange: (CGFloat) -> Void
    let onUserScroll: (Bool) -> Void
    func body(content: Content) -> some View {
        if #available(iOS 18, *) {
            content.onScrollGeometryChange(for: CGFloat.self) { g in
                g.contentSize.height - g.contentOffset.y - g.containerSize.height + g.contentInsets.bottom
            } action: { _, distance in
                onChange(distance)
            }
            .onScrollPhaseChange { _, phase in
                onUserScroll(phase == .interacting || phase == .decelerating)
            }
        } else {
            content
        }
    }
}
