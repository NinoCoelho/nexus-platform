// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import ActivityKit
import Observation
import os
import UIKit

/// The deep link waiting to be shown; views consume it when they are ready.
@MainActor
@Observable
final class DeepLinkRouter {
    static let shared = DeepLinkRouter()
    var pending: DeepLink?
}

/// What a turn looks like from outside the chat screen.
struct TurnSnapshot: Equatable {
    var server: UUID
    var session: String
    var bot: String
    var title: String
    var needsInput: Bool
    var tool: String
}

@MainActor
protocol TurnFollower: AnyObject {
    func update(_ turn: TurnSnapshot)
    func ended(server: UUID, session: String, failed: Bool)
    /// The server's list of running turns: anything else of that account is over.
    func reconcile(server: UUID, running: Set<String>)
}

/// Live Activities driven by the running app; the gateway's pushes take over in the
/// background. Also tells the gateway which turns this phone wants to hear about.
@MainActor
final class LiveActivityController: TurnFollower {
    private static let log = Logger(subsystem: "br.com.opex.nexus-platform", category: "activity")

    typealias Watch = @MainActor (_ server: UUID, _ session: String, _ activityToken: String?) async -> Void

    private let watch: Watch
    private var watched: Set<String> = []
    private var tokenTasks: [String: Task<Void, Never>] = [:]
    private var shown: [String: TurnActivityAttributes.ContentState] = [:]

    init(watch: @escaping Watch) {
        self.watch = watch
    }

    private static func key(_ server: UUID, _ session: String) -> String { "\(server.uuidString)/\(session)" }

    private func activities(_ server: UUID) -> [Activity<TurnActivityAttributes>] {
        Activity<TurnActivityAttributes>.activities.filter {
            $0.attributes.serverRef == server.uuidString
                && ($0.activityState == .active || $0.activityState == .stale)
        }
    }

    private static func content(_ state: TurnActivityAttributes.ContentState) -> ActivityContent<TurnActivityAttributes.ContentState> {
        // Without a push key nothing updates a backgrounded activity: let it go stale.
        ActivityContent(state: state, staleDate: Date().addingTimeInterval(15 * 60))
    }

    func update(_ turn: TurnSnapshot) {
        let key = Self.key(turn.server, turn.session)
        let state = TurnActivityAttributes.ContentState(
            status: turn.needsInput ? "needsInput" : "running", tool: turn.tool)
        if watched.insert(key).inserted {
            Task { await watch(turn.server, turn.session, nil) }
        }
        if let activity = activities(turn.server).first(where: { $0.attributes.sessionID == turn.session }) {
            follow(activity, server: turn.server)
            guard shown[key] != state else { return }
            shown[key] = state
            Task { await activity.update(Self.content(state)) }
            return
        }
        // iOS only lets a foreground app start one.
        guard UIApplication.shared.applicationState != .background,
              ActivityAuthorizationInfo().areActivitiesEnabled else { return }
        let attributes = TurnActivityAttributes(
            sessionID: turn.session, serverRef: turn.server.uuidString, botID: turn.bot,
            title: turn.title, startedAt: Date())
        let content = Self.content(state)
        let activity: Activity<TurnActivityAttributes>
        do {
            // Without a push entitlement there is no token; the app can still drive it.
            activity = try (try? Activity.request(attributes: attributes, content: content, pushType: .token))
                ?? Activity.request(attributes: attributes, content: content)
        } catch {
            Self.log.error("Live Activity refused: \(error.localizedDescription, privacy: .public)")
            return
        }
        Self.log.notice("Live Activity \(activity.id, privacy: .public) started")
        shown[key] = state
        follow(activity, server: turn.server)
    }

    /// Sends the activity's push token (and every rotation of it) to the gateway.
    private func follow(_ activity: Activity<TurnActivityAttributes>, server: UUID) {
        let session = activity.attributes.sessionID
        let key = Self.key(server, session)
        guard tokenTasks[key] == nil else { return }
        tokenTasks[key] = Task { [watch] in
            for await data in activity.pushTokenUpdates {
                await watch(server, session, data.map { String(format: "%02x", $0) }.joined())
            }
        }
    }

    func ended(server: UUID, session: String, failed: Bool) {
        let key = Self.key(server, session)
        watched.remove(key)
        shown[key] = nil
        tokenTasks.removeValue(forKey: key)?.cancel()
        let state = TurnActivityAttributes.ContentState(status: failed ? "failed" : "finished", tool: "")
        for activity in activities(server) where activity.attributes.sessionID == session {
            Self.log.notice("Live Activity \(activity.id, privacy: .public) ending")
            Task {
                await activity.end(ActivityContent(state: state, staleDate: nil),
                                   dismissalPolicy: .after(Date().addingTimeInterval(15 * 60)))
            }
        }
    }

    func reconcile(server: UUID, running: Set<String>) {
        for activity in activities(server) where !running.contains(activity.attributes.sessionID) {
            ended(server: server, session: activity.attributes.sessionID, failed: false)
        }
    }
}
