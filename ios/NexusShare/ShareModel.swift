// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation
import Observation
import UniformTypeIdentifiers

/// The share sheet's state. Extensions run under a tight memory limit, so files
/// are checked by size before they are read and images are downscaled.
@MainActor @Observable
final class ShareModel {
    private static let maxFiles = 10
    private static let maxFileBytes = 20 * 1_048_576
    private static let maxImageSourceBytes = 50 * 1_048_576
    private static let maxTotalBytes = 40 * 1_048_576

    let accounts = SharedAccounts.load()
    var account: UUID? { didSet { if account != oldValue { Task { await loadBots() } } } }
    var bots: [Bot] = []
    var bot: String?
    var note = ""
    var texts: [String] = []
    var files: [StagedAttachment] = []
    var error: String?
    var loading = true
    var sending = false
    var queued = false

    @ObservationIgnored private var client: NexusClient?
    @ObservationIgnored private var session: SharedSession?
    @ObservationIgnored private let providers: [NSItemProvider]
    @ObservationIgnored private let finish: (Bool) -> Void

    init(providers: [NSItemProvider], finish: @escaping (Bool) -> Void) {
        self.providers = providers
        self.finish = finish
    }

    var canSend: Bool {
        !loading && !sending && !queued && bot != nil
            && (!files.isEmpty || !texts.isEmpty || !note.trimmingCharacters(in: .whitespaces).isEmpty)
    }

    func start() async {
        await collect()
        account = accounts.active ?? accounts.profiles.first?.id
        if account == nil {
            error = L10n.tr("Abra o Nexus e entre em uma conta primeiro.")
            loading = false
        }
    }

    private func loadBots() async {
        guard let profile = accounts.profiles.first(where: { $0.id == account }) else { return }
        loading = true
        bots = []
        bot = nil
        let session = SharedSession(profile: profile)
        let client = NexusClient(profile: profile, authority: session)
        self.session = session
        self.client = client
        do {
            if session.currentToken == nil { _ = await session.renewSession(rejected: nil) }
            let found = try await client.bots()
            guard account == profile.id else { return }
            bots = found
            bot = (found.first { $0.isCoordinator } ?? found.first)?.id
            if !queued { error = nil }
        } catch {
            guard account == profile.id else { return }
            self.error = error.localizedDescription
        }
        loading = false
    }

    func send() async {
        guard let client, let target = bots.first(where: { $0.id == bot }) else { return }
        sending = true
        error = nil
        do {
            let outcome = try await ShareSender.send(client: client, bot: target, note: note,
                                                     texts: texts, files: files)
            if outcome == .queued {
                queued = true
                sending = false
            } else {
                finish(true)
            }
        } catch {
            self.error = error.localizedDescription
            sending = false
        }
    }

    func close() { finish(queued) }

    // MARK: Collecting

    private func collect() async {
        var total = 0
        for provider in providers {
            let types = provider.registeredTypeIdentifiers.compactMap { UTType($0) }
            let fileType = types.first { $0.conforms(to: .image) || $0.conforms(to: .audiovisualContent) || $0.conforms(to: .pdf) }
                ?? types.first { !$0.conforms(to: .url) && !$0.conforms(to: .plainText) && $0.conforms(to: .data) }
            let isFile = fileType != nil || types.contains(.fileURL)
                || !((provider.suggestedName ?? "") as NSString).pathExtension.isEmpty
            if isFile, let type = fileType ?? types.first(where: { $0 != .fileURL && $0.conforms(to: .data) }) {
                guard files.count < Self.maxFiles else { break }
                if let file = await load(provider, type: type, budget: Self.maxTotalBytes - total) {
                    total += file.data.count
                    files.append(file)
                } else {
                    error = L10n.tr("Algum arquivo é grande demais ou não pôde ser lido.")
                }
            } else if provider.canLoadObject(ofClass: URL.self), let url = await object(provider, URL.self) {
                texts.append(url.absoluteString)
            } else if provider.canLoadObject(ofClass: String.self), let text = await object(provider, String.self) {
                texts.append(text)
            }
        }
    }

    private func object<T: _ObjectiveCBridgeable>(_ provider: NSItemProvider, _ type: T.Type) async -> T?
    where T._ObjectiveCType: NSItemProviderReading {
        await withCheckedContinuation { done in
            _ = provider.loadObject(ofClass: type) { value, _ in done.resume(returning: value) }
        }
    }

    private func load(_ provider: NSItemProvider, type: UTType, budget: Int) async -> StagedAttachment? {
        let suggested = provider.suggestedName
        let isImage = type.conforms(to: .image)
        let limit = isImage ? Self.maxImageSourceBytes : min(Self.maxFileBytes, budget)
        return await withCheckedContinuation { done in
            _ = provider.loadFileRepresentation(forTypeIdentifier: type.identifier) { url, _ in
                // The file is only valid inside this block.
                guard let url,
                      let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize, size <= limit,
                      let data = try? Data(contentsOf: url, options: .mappedIfSafe) else {
                    return done.resume(returning: nil)
                }
                var name = suggested ?? url.lastPathComponent
                if (name as NSString).pathExtension.isEmpty {
                    let ext = url.pathExtension.isEmpty ? type.preferredFilenameExtension ?? "" : url.pathExtension
                    if !ext.isEmpty { name += "." + ext }
                }
                let file = Staging.attachment(name: name, data: data)
                done.resume(returning: file.data.count <= budget ? file : nil)
            }
        }
    }
}
