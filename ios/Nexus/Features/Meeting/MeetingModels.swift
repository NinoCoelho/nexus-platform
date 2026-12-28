// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Wire formats of meeting mode (`core/.../server/routes/meeting.py`).
enum MeetingWire {
    /// Channel byte of the microphone ("me"). 1 is system audio, which iOS cannot capture.
    static let micChannel: UInt8 = 0
    static let sampleRate = 16_000
    /// The gateway relay silently drops frames over 64 KB; stay well under it.
    static let maxPCMBytes = 32_000

    /// Binary frames: one channel byte followed by PCM16 LE mono.
    static func frames(_ pcm: Data) -> [Data] {
        stride(from: 0, to: pcm.count, by: maxPCMBytes).map { at in
            var frame = Data([micChannel])
            frame.append(pcm.subdata(in: (pcm.startIndex + at)..<(pcm.startIndex + min(at + maxPCMBytes, pcm.count))))
            return frame
        }
    }

    static func json(_ object: [String: Any]) -> String {
        String(decoding: (try? JSONSerialization.data(withJSONObject: object)) ?? Data("{}".utf8), as: UTF8.self)
    }
}

struct MeetingLine: Identifiable, Equatable {
    let id: Int
    let speaker: String
    let text: String
    let at: Double
}

struct MeetingCard: Identifiable, Equatable {
    let kind: String
    let title: String
    let body: String
    var id: String { title }
}

/// One server -> client text frame. Unknown fields and types are ignored.
struct MeetingEvent: Decodable {
    struct Card: Decodable { var kind: String?; var title: String?; var body: String? }
    var type: String
    var text: String?
    var speaker: String?
    var at: Double?
    var items: [Card]?
    var topic: String?
    var meetingID: String?
    var lines: Int?

    enum CodingKeys: String, CodingKey {
        case type, text, speaker, at, items, topic, lines
        case meetingID = "meeting_id"
    }
}

/// `GET /meetings`
struct MeetingSummary: Decodable, Identifiable, Equatable {
    var id: String
    var title: String
    var started: String?
    var topic: String?
    var durationS: Double?
    var hasNote: Bool?

    enum CodingKeys: String, CodingKey {
        case id, title, started, topic
        case durationS = "duration_s"
        case hasNote = "has_note"
    }
}

struct MeetingList: Decodable { var meetings: [MeetingSummary] }

/// `GET /meetings/{id}`
struct MeetingDetail: Decodable {
    var id: String
    var title: String
    var note: String?
    var actions: String?
    var transcript: String?
}

/// `GET /config` — only the group permissions the gateway reports.
struct HostConfig: Decodable {
    struct Host: Decodable { var features: [String: Bool]? }
    var host: Host?
    /// Same rule as the web (`featureAllowed`): a flag the server does not report is allowed.
    func allows(_ flag: String) -> Bool { host?.features?[flag] ?? true }
}

extension NexusClient {
    func meetings() async throws -> [MeetingSummary] {
        let list: MeetingList = try await get("meetings")
        return list.meetings
    }

    func meeting(_ id: String) async throws -> MeetingDetail { try await get("meetings/\(id)") }

    func hostConfig() async throws -> HostConfig { try await get("config") }
}
