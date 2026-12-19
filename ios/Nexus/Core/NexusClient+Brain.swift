// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Cérebro: memórias/insights do agente + grafo de conhecimento. Mesmo contrato do
/// web (`web/src/components/brain/api.ts` e `components/graph/api.ts`).
struct BrainNote: Decodable, Identifiable, Hashable {
    var key: String
    var kind: String?
    var title: String?
    var preview: String?
    var tags: [String]?
    var pinned: Bool?
    var confidence: String?
    var sourcePath: String?
    var ts: String?
    var id: String { key }
    enum CodingKeys: String, CodingKey { case key, kind, title, preview, tags, pinned, confidence, ts; case sourcePath = "source_path" }
}

struct BrainOverview: Decodable {
    struct Entity: Decodable, Identifiable { var id: Int; var name: String; var type: String? }
    struct Graph: Decodable { var enabled: Bool?; var entities: Int?; var relations: Int?; var top: [Entity]? }
    var memories: Int?
    var insights: Int?
    var pinned: Int?
    var newThisWeek: Int?
    var lastUpdated: String?
    var graph: Graph?
    enum CodingKeys: String, CodingKey {
        case memories, insights, pinned, graph
        case newThisWeek = "new_this_week", lastUpdated = "last_updated"
    }
}

struct KEntity: Decodable, Identifiable, Hashable {
    var id: Int
    var name: String
    var type: String?
    var degree: Int?
}

struct KEdge: Decodable, Hashable {
    var source: Int
    var target: Int
    var relation: String?
    var strength: Double?
}

struct KSubgraph: Decodable {
    var enabled: Bool?
    var nodes: [KEntity] = []
    var edges: [KEdge] = []
}

struct KRelation: Decodable, Identifiable, Hashable {
    var entityId: Int
    var entityName: String
    var entityType: String?
    var relation: String
    var direction: String
    var strength: Double?
    var id: String { "\(entityId)|\(relation)|\(direction)" }
    enum CodingKeys: String, CodingKey {
        case relation, direction, strength
        case entityId = "entity_id", entityName = "entity_name", entityType = "entity_type"
    }
}

struct KChunk: Decodable, Identifiable, Hashable {
    var chunkId: String
    var sourcePath: String
    var heading: String?
    var id: String { chunkId }
    enum CodingKeys: String, CodingKey { case heading; case chunkId = "chunk_id", sourcePath = "source_path" }
}

struct KDetail: Decodable {
    struct Entity: Decodable { var id: Int; var name: String; var type: String?; var description: String? }
    var enabled: Bool?
    var entity: Entity?
    var typePath: [String]?
    var degree: Int?
    var relations: [KRelation] = []
    var chunks: [KChunk] = []
    enum CodingKeys: String, CodingKey { case enabled, entity, degree, relations, chunks; case typePath = "type_path" }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        enabled = try? c.decode(Bool.self, forKey: .enabled)
        entity = try? c.decode(Entity.self, forKey: .entity)
        typePath = try? c.decode([String].self, forKey: .typePath)
        degree = try? c.decode(Int.self, forKey: .degree)
        relations = (try? c.decode([KRelation].self, forKey: .relations)) ?? []
        chunks = (try? c.decode([KChunk].self, forKey: .chunks)) ?? []
    }
}

extension NexusClient {
    private struct Ok: Decodable { var ok: Bool? }
    private struct KeyBody: Encodable { var key: String }

    func brainOverview() async throws -> BrainOverview { try await get("brain/overview") }

    func brainFeed(limit: Int = 100, kind: String? = nil) async throws -> [BrainNote] {
        struct R: Decodable { var items: [BrainNote] }
        var q = ["limit": String(limit)]
        if let kind { q["kind"] = kind }
        let r: R = try await get("brain/feed", query: q)
        return r.items
    }

    func brainPin(key: String, pinned: Bool) async throws {
        _ = try await run(request("brain/memory/pin", method: "POST", body: KeyBody(key: key), query: ["pinned": pinned ? "true" : "false"]))
    }

    func brainForget(key: String) async throws {
        _ = try await run(request("brain/memory/forget", method: "POST", body: KeyBody(key: key)))
    }

    func knowledgeEntities(search: String, limit: Int = 100) async throws -> [KEntity] {
        struct R: Decodable { var entities: [KEntity]? }
        var q = ["limit": String(limit)]
        if !search.isEmpty { q["search"] = search }
        let r: R = try await get("graph/knowledge/entities", query: q)
        return (r.entities ?? []).sorted { ($0.degree ?? 0) > ($1.degree ?? 0) }
    }

    func knowledgeDetail(id: Int) async throws -> KDetail { try await get("graph/knowledge/entity/\(id)") }

    func knowledgeSubgraph(seed: Int, hops: Int = 2) async throws -> KSubgraph {
        try await get("graph/knowledge/subgraph", query: ["seed": String(seed), "hops": String(hops), "width": "25"])
    }
}
