// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import XCTest
@testable import Nexus

final class VaultViewsTests: XCTestCase {
    func testKindDetectionByExtensionAndFrontmatter() {
        XCTAssertEqual(VaultKind.detect(path: "a.csv", text: nil), .csv)
        XCTAssertEqual(VaultKind.detect(path: "a.PNG", text: nil), .image)
        XCTAssertEqual(VaultKind.detect(path: "a.pdf", text: nil), .pdf)
        // SVG doesn't decode via UIImage: goes to QuickLook (.other).
        XCTAssertEqual(VaultKind.detect(path: "logo.svg", text: nil), .other)
        XCTAssertEqual(VaultKind.detect(path: "n.md", text: "# só texto"), .markdown)
        XCTAssertEqual(VaultKind.detect(path: "b.md", text: "---\nkanban-plugin: basic\n---\n# x"), .kanban)
        XCTAssertEqual(VaultKind.detect(path: "t.md", text: "---\ndata-table-plugin: basic\n---\n"), .datatable)
        XCTAssertEqual(VaultKind.detect(path: "c.md", text: "---\ncalendar-plugin: basic\n---\n"), .calendar)
        XCTAssertEqual(VaultKind.detect(path: "d.md", text: "---\ndata-dashboard: true\n---\n"), .dashboard)
        // The key only counts inside the frontmatter, not in the body.
        XCTAssertEqual(VaultKind.detect(path: "e.md", text: "---\ntitle: x\n---\nkanban-plugin: basic"), .markdown)
    }

    func testCSVParserHandlesQuotesAndNewlines() {
        let rows = CSVParser.parse("a,b\n\"x,1\",\"he said \"\"hi\"\"\"\n\"multi\nline\",z\n")
        XCTAssertEqual(rows, [["a", "b"], ["x,1", "he said \"hi\""], ["multi\nline", "z"]])
        XCTAssertEqual(CSVParser.parse("a\tb\r\n1\t2", tab: true), [["a", "b"], ["1", "2"]])
    }

    func testKanbanBoardDecodesWithMissingOptionalFields() throws {
        let json = #"{"path":"b.md","title":"B","lanes":[{"id":"l1","title":"To do","cards":[{"id":"c1","title":"T","priority":"high","labels":["x"]}]},{"id":"l2"}]}"#
        let b = try JSONDecoder().decode(KanbanBoard.self, from: Data(json.utf8))
        XCTAssertEqual(b.lanes.count, 2)
        XCTAssertEqual(b.lanes[0].cards[0].priority, "high")
        XCTAssertTrue(b.lanes[1].cards.isEmpty)
        XCTAssertEqual(b.lanes[1].title, "l2")
    }

    func testDataTableDecodesRowsAndPicksTitleField() throws {
        let json = #"{"path":"t.md","schema":{"title":"T","fields":[{"name":"id","kind":"number"},{"name":"nome","label":"Nome","kind":"text"}]},"rows":[{"_id":"1","id":1,"nome":"Ana","ok":true}]}"#
        let t = try JSONDecoder().decode(DataTable.self, from: Data(json.utf8))
        XCTAssertEqual(t.titleField, "nome")
        XCTAssertEqual(t.rows[0]["id"]?.display, "1")
        XCTAssertEqual(t.rows[0]["nome"]?.display, "Ana")
        XCTAssertEqual(t.rows[0]["ok"]?.boolValue, true)
    }

    func testCalendarEventOccurrenceKeyIsUniquePerOccurrence() throws {
        let a = try JSONDecoder().decode(CalendarEvent.self, from: Data(#"{"id":"e","title":"T","start":"2026-01-01T10:00:00Z","occurrence_start":"2026-01-08T10:00:00Z","path":"c.md"}"#.utf8))
        let b = try JSONDecoder().decode(CalendarEvent.self, from: Data(#"{"id":"e","title":"T","start":"2026-01-01T10:00:00Z","occurrence_start":"2026-01-15T10:00:00Z","path":"c.md"}"#.utf8))
        XCTAssertNotEqual(a.occurrenceKey, b.occurrenceKey)
    }

    func testMarkdownTableParsing() {
        let blocks = MarkdownText(markdown: "antes\n\n| A | B |\n|---|:-:|\n| 1 | 2 |\n| 3 |\n\ndepois").parse("antes\n\n| A | B |\n|---|:-:|\n| 1 | 2 |\n| 3 |\n\ndepois")
        guard blocks.count == 3, case .table(let h, let r) = blocks[1] else { return XCTFail("expected paragraph, table, paragraph: \(blocks)") }
        XCTAssertEqual(h, ["A", "B"]); XCTAssertEqual(r, [["1", "2"], ["3"]])
        if case .paragraph = MarkdownText(markdown: "").parse("| só | pipes |")[0] {} else { XCTFail("without a separator it becomes a paragraph") }
    }

    func testDateParsingDayAndISO() {
        XCTAssertNotNil(DateParsing.date("2026-03-05"))
        XCTAssertNotNil(DateParsing.date("2026-03-05T10:00:00Z"))
        XCTAssertNotNil(DateParsing.date("2026-03-05T10:00:00.123Z"))
        XCTAssertEqual(DateParsing.dayString(DateParsing.date("2026-03-05")!), "2026-03-05")
    }
}
