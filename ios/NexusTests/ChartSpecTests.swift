// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import XCTest
@testable import Nexus

final class ChartSpecTests: XCTestCase {
    /// Real case: inbox/empresas/opex/setor-regiao-promissor.md (chart didn't render on iPhone).
    func testRealNoteChartFromTable() throws {
        let spec = ChartParser.parse("""
        from: table
        type: line
        x: Descrição
        y: ["2023","2024","2025"]
        title: "Trajetória anual (2023, 2024, 2025) por categoria"
        """)
        XCTAssertEqual(spec.kind, .line)
        XCTAssertEqual(spec.ys, ["2023", "2024", "2025"])
        XCTAssertEqual(spec.title, "Trajetória anual (2023, 2024, 2025) por categoria")
        let table = MdTable(
            headers: ["SH2", "Descrição", "2023", "2024", "2025", "Δ 24→25"],
            rows: [["**84**", "Máquinas mecânicas", "34,7", "41,1", "**47,0**", "**+14,4%**"],
                   ["85", "Elétricos", "28,7", "31,0", "30,1", "−2,8%"]])
        let d = try ChartParser.resolve(spec, table: table)
        XCTAssertEqual(d.series, ["2023", "2024", "2025"])
        XCTAssertEqual(d.rows.count, 2)
        XCTAssertEqual(d.rows[0].values, [34.7, 41.1, 47.0])
    }

    func testNumbersAndInlineData() throws {
        XCTAssertEqual(ChartParser.toNumber("1.234,56"), 1234.56)
        XCTAssertEqual(ChartParser.toNumber("−2,8%"), -2.8)
        XCTAssertEqual(ChartParser.toNumber("1,234.5"), 1234.5)
        XCTAssertNil(ChartParser.toNumber("—"))
        let spec = ChartParser.parse("""
        type: bar
        x: [Jan, Feb, Mar]
        y: [1, 2, 3]
        """)
        let d = try ChartParser.resolve(spec, table: nil)
        XCTAssertEqual(d.rows.map(\.x), ["Jan", "Feb", "Mar"])
        let j = ChartParser.parse(#"{"chartType":"pie","data":[{"label":"a","value":3},{"label":"b","value":5}]}"#)
        XCTAssertEqual(j.kind, .pie)
        XCTAssertEqual(try ChartParser.resolve(j, table: nil).rows.count, 2)
    }

    func testAggregationAndMissingColumn() throws {
        let t = MdTable(headers: ["UF", "V"], rows: [["SP", "1"], ["SP", "2"], ["RJ", "5"]])
        var s = ChartParser.parse("from: table\nx: UF\ny: sum:V")
        XCTAssertEqual(try ChartParser.resolve(s, table: t).rows.map { $0.values[0] }, [3, 5])
        s = ChartParser.parse("from: table\nx: Nope\ny: V")
        XCTAssertThrowsError(try ChartParser.resolve(s, table: t))
        XCTAssertThrowsError(try ChartParser.resolve(ChartParser.parse("from: table\nx: UF\ny: V"), table: nil))
    }
}

final class FrontMatterTests: XCTestCase {
    func testStripsStackedFrontMatter() {
        let md = "---\ntitle: a\ntags: []\n---\n\n---\ntitle: b\n---\n\n# Oi\n\ntexto"
        XCTAssertEqual(MarkdownText.strippingFrontMatter(md).trimmingCharacters(in: .whitespacesAndNewlines), "# Oi\n\ntexto")
        XCTAssertEqual(MarkdownText.strippingFrontMatter("# A\n\n---\n\nB"), "# A\n\n---\n\nB")
    }
}
