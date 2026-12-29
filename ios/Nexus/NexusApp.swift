// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import UserNotifications

final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    func application(
        _ application: UIApplication,
        didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data
    ) {
        let token = deviceToken.map { String(format: "%02x", $0) }.joined()
        // Stores the token; registration at POST /api/devices/push happens now
        // (if there is already a session) or right after login.
        ServerStore.shared.apnsToken = token
        Task(priority: .utility) { await ServerStore.shared.registerPushIfPossible() }
    }

    func application(
        _ application: UIApplication,
        didFailToRegisterForRemoteNotificationsWithError error: Error
    ) {
        print("APNs registration failed: \(error.localizedDescription)")
    }

    // Pushes show as banners even in the foreground, except for the chat on screen.
    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        if let link = DeepLink(userInfo: notification.request.content.userInfo),
           await ChatStore.shared.isVisible(link) {
            return []
        }
        return [.banner, .sound]
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse
    ) async {
        // Deep link: open the app on the chat the push is about.
        if let link = DeepLink(userInfo: response.notification.request.content.userInfo) {
            await MainActor.run { DeepLinkRouter.shared.pending = link }
        }
    }
}

/// Identifies the build in Settings -> About.
enum BuildInfo {
    static var stamp: String {
        Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "1"
    }
}

@main
struct NexusApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @State private var servers = ServerStore.shared
    @State private var languages = LanguageStore.shared

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(servers)
                .environment(\.locale, languages.locale)
                .onReceive(NotificationCenter.default.publisher(for: NSLocale.currentLocaleDidChangeNotification)) { _ in
                    languages.refresh()
                }
                .task(id: servers.isSignedIn) {
                    // Only asks for permission after signing in — not on the first frame.
                    if servers.isSignedIn { await requestPushIfNeeded() }
                }
        }
    }

    private func requestPushIfNeeded() async {
        #if DEBUG
        if ProcessInfo.processInfo.environment["NEXUS_DEBUG_NOPUSH"] != nil { return }
        #endif
        let center = UNUserNotificationCenter.current()
        guard let granted = try? await center.requestAuthorization(options: [.alert, .sound, .badge]), granted else { return }
        await MainActor.run {
            UIApplication.shared.registerForRemoteNotifications()
        }
    }
}


