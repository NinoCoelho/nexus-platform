// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Porta Swift de `web/src/components/markdown/chartSpec.ts`: parser do spec de
/// ```chart (JSON ou YAML simples) + resolução contra a tabela GFM anterior.
enum ChartKind: String {
    case bar, stackedBar = "stacked-bar", line, area, pie, scatter

    static func parse(_ raw: Any?) -> ChartKind? {
        guard let s = (raw as? String)?.trimmingCharacters(in: .whitespaces).lowercased()
            .replacingOccurrences(of: "_", with: "-").replacingOccurrences(of: " ", with: "-") else { return nil }
        let alias = ["stacked": "stacked-bar", "stackedbar": "stacked-bar", "bar-stacked": "stacked-bar",
                     "donut": "pie", "doughnut": "pie", "scatter-plot": "scatter"]
        return ChartKind(rawValue: alias[s] ?? s)
    }
}

struct ChartSpec {
    var kind: ChartKind?
    var from: String?
    var ys: [String] = []
    var title: String?
    var x: String?
    var y: String?
    var data: [[String: Any]] = []
    var xValues: [Any] = []
    var yValues: [Any] = []
    var ySeriesLabel: String?
    var xLabel: String?
    var yLabel: String?
}

struct ChartSeriesData {
    /// `x` + um valor por série (índice = posição em `series`).
    var rows: [(x: String, values: [Double?])] = []
    var series: [String] = []
}

struct MdTable: Equatable {
    var headers: [String]
    var rows: [[String]]
}

enum ChartError: LocalizedError {
    case msg(String)
    var errorDescription: String? { if case .msg(let m) = self { return m }; return nil }
}

enum ChartParser {
    // MARK: Spec

    static func parse(_ code: String) -> ChartSpec {
        let trimmed = code.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.hasPrefix("{"), let d = trimmed.data(using: .utf8),
           let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
            return normalize(obj)
        }
        return normalize(parseYAML(code))
    }

    static func normalize(_ r: [String: Any]) -> ChartSpec {
        func pick(_ keys: String...) -> Any? { keys.lazy.compactMap { r[$0] }.first { !($0 is NSNull) } }
        var s = ChartSpec()
        s.kind = ChartKind.parse(pick("type", "chartType", "kind"))
        s.from = (pick("from", "source") as? String)?.trimmingCharacters(in: .whitespaces).lowercased()
        s.title = pick("title") as? String
        s.xLabel = pick("xLabel", "x_label", "xAxisLabel") as? String
        s.yLabel = pick("yLabel", "y_label", "yAxisLabel") as? String
        s.data = (pick("data", "rows", "points") as? [Any])?.compactMap { $0 as? [String: Any] } ?? []
        let xRaw = pick("x", "xField", "xKey", "xAxis"), yRaw = pick("y", "yField", "yKey", "yAxis")
        let table = s.from == "table"
        if let x = xRaw as? String { s.x = x } else if let a = xRaw as? [Any] { s.xValues = a }
        if let y = yRaw as? String {
            s.y = y
            if table { s.ys = y.split(separator: "+").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty } }
        } else if let a = yRaw as? [Any] {
            if table { s.ys = a.map(str) } else { s.yValues = a }
        } else if let d = yRaw as? [String: Any] {
            for (k, v) in d { if let a = v as? [Any] { s.yValues = a; s.ySeriesLabel = k; break } }
        }
        return s
    }

    // MARK: YAML mínimo

    static func scalar(_ raw: String) -> Any {
        let v = raw.trimmingCharacters(in: .whitespaces)
        if v.isEmpty { return "" }
        if v == "true" { return true }
        if v == "false" { return false }
        if v == "null" || v == "~" { return NSNull() }
        if v.count >= 2, (v.hasPrefix("\"") && v.hasSuffix("\"")) || (v.hasPrefix("'") && v.hasSuffix("'")) {
            return String(v.dropFirst().dropLast())
        }
        if let n = Double(v), let f = v.first, f.isNumber || f == "-" { return n }
        return v
    }

    private static func splitTop(_ inner: String) -> [String] {
        var parts: [String] = [], buf = "", depth = 0, quote: Character?
        for ch in inner {
            if let q = quote { buf.append(ch); if ch == q { quote = nil }; continue }
            if ch == "\"" || ch == "'" { quote = ch; buf.append(ch); continue }
            if ch == "," && depth == 0 { parts.append(buf); buf = ""; continue }
            if ch == "{" || ch == "[" { depth += 1 } else if ch == "}" || ch == "]" { depth -= 1 }
            buf.append(ch)
        }
        if !buf.trimmingCharacters(in: .whitespaces).isEmpty { parts.append(buf) }
        return parts
    }

    static func inlineArray(_ src: String) -> [Any] {
        let t = src.trimmingCharacters(in: .whitespaces)
        if let d = t.data(using: .utf8), let a = try? JSONSerialization.jsonObject(with: d) as? [Any] { return a }
        let inner = t.drop { $0 == "[" }.reversed().drop { $0 == "]" }.reversed()
        return splitTop(String(inner)).map { scalar($0) }
    }

    static func inlineObject(_ src: String) -> [String: Any]? {
        let t = src.trimmingCharacters(in: .whitespaces)
        let inner = String(t.drop { $0 == "{" }.reversed().drop { $0 == "}" }.reversed())
        var out: [String: Any] = [:]
        for p in splitTop(inner) {
            guard let i = p.firstIndex(of: ":") else { return nil }
            let key = p[..<i].trimmingCharacters(in: CharacterSet.whitespaces.union(CharacterSet(charactersIn: "\"'")))
            out[key] = value(String(p[p.index(after: i)...]))
        }
        return out
    }

    private static func value(_ raw: String) -> Any {
        let t = raw.trimmingCharacters(in: .whitespaces)
        if t.hasPrefix("[") { return inlineArray(t) }
        if t.hasPrefix("{"), let o = inlineObject(t) { return o }
        return scalar(t)
    }

    private static func keyValue(_ line: String) -> (String, String)? {
        guard let re = try? NSRegularExpression(pattern: #"^([\w-]+)\s*:\s*(.*)$"#),
              let m = re.firstMatch(in: line, range: NSRange(line.startIndex..., in: line)),
              let k = Range(m.range(at: 1), in: line), let v = Range(m.range(at: 2), in: line) else { return nil }
        return (String(line[k]), String(line[v]))
    }

    static func parseYAML(_ text: String) -> [String: Any] {
        var result: [String: Any] = [:]
        var pending: String?
        var list: [Any]?
        var item: [String: Any]?
        var listIndent = -1

        func flushItem() { if let i = item { list?.append(i); item = nil } }
        func commit() {
            flushItem()
            if let k = pending, let l = list { result[k] = l }
            pending = nil; list = nil; listIndent = -1
        }

        for raw in text.split(separator: "\n", omittingEmptySubsequences: true).map(String.init) {
            let line = raw.trimmingCharacters(in: .whitespaces)
            if line.isEmpty || line.hasPrefix("#") { continue }
            let indent = raw.prefix { $0 == " " || $0 == "\t" }.count
            if line.hasPrefix("-"), pending != nil {
                if list == nil { list = []; listIndent = indent }
                flushItem()
                let content = String(line.dropFirst()).trimmingCharacters(in: .whitespaces)
                if content.hasPrefix("{"), let o = inlineObject(content) { list?.append(o) }
                else if let (k, v) = keyValue(content) { item = [k: value(v)] }
                else { list?.append(scalar(content)) }
                continue
            }
            if item != nil, indent > listIndent, let (k, v) = keyValue(line) { item?[k] = value(v); continue }
            if pending != nil { commit() }
            guard let (k, v) = keyValue(line) else { continue }
            let t = v.trimmingCharacters(in: .whitespaces)
            if t.isEmpty || t == "|" { pending = k } else { result[k] = value(t) }
        }
        commit()
        return result
    }

    // MARK: Tabelas

    /// Número tolerante a "1.234,56", "47,0", "+14,4%", "−2,8%".
    static func toNumber(_ raw: String?) -> Double? {
        guard let raw else { return nil }
        var s = raw.replacingOccurrences(of: "−", with: "-")
        s = String(s.filter { "0123456789.,-+eE".contains($0) })
        guard s.contains(where: \.isNumber) else { return nil }
        let comma = s.lastIndex(of: ","), dot = s.lastIndex(of: ".")
        if let c = comma, dot == nil || c > dot! {
            s = s.replacingOccurrences(of: ".", with: "").replacingOccurrences(of: ",", with: ".")
        } else {
            s = s.replacingOccurrences(of: ",", with: "")
        }
        return Double(s)
    }

    private static func col(_ t: MdTable, _ name: String) -> Int? {
        let n = name.trimmingCharacters(in: .whitespaces).lowercased()
        return t.headers.firstIndex { $0.trimmingCharacters(in: .whitespaces).lowercased() == n }
    }

    /// Resolve x / y(s) de um spec `from: table` contra a tabela.
    static func tableSeries(_ spec: ChartSpec, _ t: MdTable) throws -> ChartSeriesData {
        guard let xName = spec.x else { throw ChartError.msg("`x` ausente") }
        guard let xi = col(t, xName) else { throw ChartError.msg("coluna \"\(xName)\" não existe na tabela") }
        guard let first = spec.ys.first else { throw ChartError.msg("`y` ausente") }
        let lower = first.lowercased()
        for kind in ["count", "sum", "avg"] where lower == kind || lower.hasPrefix(kind + ":") {
            let colName = String(first.dropFirst(kind.count + 1))
            if kind != "count" && colName.isEmpty { break }
            var vi = -1
            if kind != "count" {
                guard let i = col(t, colName) else { throw ChartError.msg("coluna \"\(colName)\" não existe na tabela") }
                vi = i
            }
            var order: [String] = [], groups: [String: (sum: Double, n: Int)] = [:]
            for r in t.rows {
                let key = xi < r.count ? r[xi] : ""
                guard let v = kind == "count" ? 1 : toNumber(vi < r.count ? r[vi] : nil) else { continue }
                if groups[key] == nil { order.append(key) }
                var g = groups[key] ?? (0, 0); g.sum += v; g.n += 1; groups[key] = g
            }
            let name = kind == "count" ? "count" : "\(kind)(\(t.headers[vi]))"
            return ChartSeriesData(rows: order.map { k in
                let g = groups[k]!
                return (k, [kind == "avg" ? g.sum / Double(g.n) : g.sum])
            }, series: [name])
        }
        let yi = try spec.ys.map { y -> Int in
            guard let i = col(t, y) else { throw ChartError.msg("coluna \"\(y)\" não existe na tabela") }
            return i
        }
        let rows = t.rows.map { r -> (x: String, values: [Double?]) in
            (xi < r.count ? r[xi] : "", yi.map { $0 < r.count ? toNumber(r[$0]) : nil })
        }.filter { $0.values.contains { $0 != nil } }
        return ChartSeriesData(rows: rows, series: yi.map { t.headers[$0] })
    }

    /// Dados do spec sem tabela (`data:` ou arrays paralelos).
    static func inlineSeries(_ spec: ChartSpec) -> ChartSeriesData {
        let name = spec.yLabel ?? spec.ySeriesLabel ?? spec.y ?? "Valor"
        var rows: [(x: String, values: [Double?])] = []
        if !spec.xValues.isEmpty, !spec.yValues.isEmpty {
            for i in 0..<min(spec.xValues.count, spec.yValues.count) {
                guard let y = num(spec.yValues[i]) else { continue }
                rows.append((str(spec.xValues[i]), [y]))
            }
        } else {
            for o in spec.data {
                let xv = o[spec.x ?? "x"] ?? o["x"] ?? o["label"] ?? o["name"]
                let yv = o[spec.y ?? "y"] ?? o["y"] ?? o["value"] ?? o["count"] ?? 0
                guard let y = num(yv) else { continue }
                rows.append((xv.map(str) ?? "", [y]))
            }
        }
        return ChartSeriesData(rows: rows, series: [name])
    }

    /// Número inteiro sem ".0" (anos em YAML sem aspas viram Double).
    static func str(_ v: Any) -> String {
        if let d = v as? Double, d == d.rounded(), abs(d) < 1e15 { return String(Int(d)) }
        return "\(v)"
    }

    private static func num(_ v: Any) -> Double? {
        if let d = v as? Double { return d }
        if let i = v as? Int { return Double(i) }
        if let s = v as? String { return toNumber(s) }
        return nil
    }

    static func resolve(_ spec: ChartSpec, table: MdTable?) throws -> ChartSeriesData {
        let out: ChartSeriesData
        if spec.from == "table" {
            guard let table else { throw ChartError.msg("`from: table` precisa de uma tabela logo acima do gráfico") }
            out = try tableSeries(spec, table)
        } else {
            out = inlineSeries(spec)
        }
        guard !out.rows.isEmpty else { throw ChartError.msg("sem dados para o gráfico") }
        return out
    }
}
