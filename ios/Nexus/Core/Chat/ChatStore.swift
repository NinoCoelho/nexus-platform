// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation
import Network
import Observation

struct SessionActivity: Equatable {
    var running = false
    var needsInput = false
    /// A turn ended while the chat was not on screen.
    var unread = false
}

/// Every open chat of every account, plus what is going on in the others.
@MainActor
@Observable
final class ChatStore {
    static let shared: ChatStore = {
        let store = ChatStore(servers: .shared)
        store.follower = LiveActivityController { server, session, token in
            await ServerStore.shared.context(server)?.client.watchTurn(
                sessionId: session, serverRef: server.uuidString, activityToken: token)
        }
        return store
    }()

    /// By account, then session id.
    private(set) var activity: [UUID: [String: SessionActivity]] = [:]

    @ObservationIgnored let servers: ServerStore
    /// Live Activity and push watch; none in tests unless they set one.
    @ObservationIgnored var follower: (any TurnFollower)?
    /// Not observed: a view looks its model up while rendering.
    @ObservationIgnored private var models: [String: ChatSessionModel] = [:]
    @ObservationIgnored private var watchers: [UUID: Task<Void, Never>] = [:]
    @ObservationIgnored private var monitor: NWPathMonitor?
    @ObservationIgnored private var online = true

    init(servers: ServerStore) {
        self.servers = servers
    }

    private static func key(_ server: UUID, _ session: String?, _ project: String?) -> String {
        "\(server.uuidString)/" + (session.map { "s:\($0)" } ?? "new:\(project ?? "")")
    }

    func model(server: UUID, sessionID: String?, projectID: String?) -> ChatSessionModel {
        let key = Self.key(server, sessionID, projectID)
        if let model = models[key] {
            // A push can open a chat before the bots have loaded.
            if model.projectID == nil { model.projectID = projectID }
            return model
        }
        let model = ChatSessionModel(serverID: server, sessionID: sessionID, projectID: projectID, store: self)
        models[key] = model
        return model
    }

    /// The session id changed (assigned to a new chat, or rotated by clear context).
    /// A new chat stays reachable by its bot too.
    func rekey(_ model: ChatSessionModel, from old: String?) {
        if let old {
            models[Self.key(model.serverID, old, nil)] = nil
        }
        if let sid = model.sessionID { models[Self.key(model.serverID, sid, nil)] = model }
    }

    func changed(_ model: ChatSessionModel) {
        guard let sid = model.sessionID else { return }
        if models[Self.key(model.serverID, sid, nil)] !== model { rekey(model, from: nil) }
        running(model.running, server: model.serverID, session: sid)
        follow(model)
    }

    /// A running chat moved (tool, approval): tell the outside.
    func follow(_ model: ChatSessionModel) {
        guard let follower, model.running, let sid = model.sessionID else { return }
        follower.update(TurnSnapshot(
            server: model.serverID, session: sid, bot: model.projectID ?? "", title: model.title,
            needsInput: model.pending != nil,
            tool: model.state.liveTurn?.tools.last(where: { $0.state == .running })?.name ?? ""))
    }

    /// The chat of a push is on screen right now.
    func isVisible(_ link: DeepLink) -> Bool {
        guard let server = link.server ?? servers.activeID else { return false }
        return models[Self.key(server, link.session, nil)]?.visible == true
    }

    func seen(_ model: ChatSessionModel) {
        guard let sid = model.sessionID else { return }
        set(model.serverID, sid) { $0.unread = false }
    }

    func needsInput(_ value: Bool, server: UUID, session: String) {
        set(server, session) { $0.needsInput = value }
    }

    private func running(_ value: Bool, server: UUID, session: String) {
        let visible = models[Self.key(server, session, nil)]?.visible == true
        if !value {
            follower?.ended(server: server, session: session,
                            failed: models[Self.key(server, session, nil)]?.state.error != nil)
        }
        set(server, session) {
            if $0.running, !value, !visible { $0.unread = true }
            $0.running = value
        }
    }

    private func set(_ server: UUID, _ session: String, _ change: (inout SessionActivity) -> Void) {
        var value = activity[server]?[session] ?? SessionActivity()
        change(&value)
        let next = value == SessionActivity() ? nil : value
        if activity[server]?[session] != next { activity[server, default: [:]][session] = next }
    }

    // MARK: - Accounts

    /// Watches every saved account and drops what belongs to removed ones.
    func sync() {
        let ids = Set(servers.profiles.map(\.id))
        for (id, task) in watchers where !ids.contains(id) {
            task.cancel()
            watchers[id] = nil
            activity[id] = nil
        }
        for (key, model) in models where !ids.contains(model.serverID) {
            model.shutdown()
            models[key] = nil
        }
        for id in ids where watchers[id] == nil { watch(id) }
        startMonitor()
    }

    private func watch(_ id: UUID) {
        watchers[id] = Task { [weak self] in
            var delay = 1.0
            while !Task.isCancelled {
                guard let client = self?.servers.context(id)?.client else { return }
                let stream = client.notificationEvents()
                await self?.snapshot(id, client: client)
                do {
                    for try await event in stream {
                        if Task.isCancelled { return }
                        delay = 1
                        self?.handle(event, server: id)
                    }
                } catch {
                    // Offline or signed out: retry, slower each time.
                }
                try? await Task.sleep(for: .seconds(delay))
                delay = min(delay * 2, 30)
            }
        }
    }

    /// What started before we were listening. Older servers lack the route.
    private func snapshot(_ id: UUID, client: NexusClient) async {
        guard let turns = try? await client.activeTurns() else { return }
        let running = Dictionary(turns.map { ($0.sessionId, $0.needsInput ?? false) }, uniquingKeysWith: { a, _ in a })
        for (sid, value) in activity[id] ?? [:] where value.running && running[sid] == nil {
            self.running(false, server: id, session: sid)
        }
        follower?.reconcile(server: id, running: Set(running.keys))
        for (sid, needs) in running {
            set(id, sid) { $0.running = true; $0.needsInput = needs }
        }
    }

    func handle(_ event: SSEEvent, server: UUID) {
        let data = try? JSONDecoder().decode(JSONValue.self, from: Data(event.data.utf8))
        guard let sid = data?["session_id"]?.stringValue else { return }
        switch event.event ?? "" {
        case "turn_started": running(true, server: server, session: sid)
        case "turn_settled": running(false, server: server, session: sid)
        case "user_request", "user_request_auto": needsInput(true, server: server, session: sid)
        case "user_request_answered", "user_request_cancelled": needsInput(false, server: server, session: sid)
        default: break
        }
    }

    // MARK: - Foreground and network

    func resume() {
        for task in watchers.values { task.cancel() }
        watchers = [:]
        sync()
        var seen = Set<ObjectIdentifier>()
        for model in models.values where seen.insert(ObjectIdentifier(model)).inserted {
            if model.running || model.visible { model.resume() }
        }
    }

    private func startMonitor() {
        guard monitor == nil else { return }
        let monitor = NWPathMonitor()
        monitor.pathUpdateHandler = { [weak self] path in
            let up = path.status == .satisfied
            Task { @MainActor in
                guard let self, up != self.online else { return }
                self.online = up
                if up { self.resume() }
            }
        }
        monitor.start(queue: .global(qos: .utility))
        self.monitor = monitor
    }
}
