// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import XCTest
@testable import Nexus

final class ServerURLTests: XCTestCase {
    func testAddsHTTPSAndStripsPath() throws {
        XCTAssertEqual(try ServerURL.normalize("nexus.empresa.com.br/app?x=1#y", allowLoopbackHTTP: false).absoluteString, "https://nexus.empresa.com.br")
        XCTAssertEqual(try ServerURL.normalize("  HTTPS://Nexus.Empresa.com:8443/  ", allowLoopbackHTTP: false).absoluteString, "https://nexus.empresa.com:8443")
    }

    func testRejectsPlainHTTPExceptLoopbackInDebug() {
        XCTAssertThrowsError(try ServerURL.normalize("http://nexus.empresa.com", allowLoopbackHTTP: true)) {
            XCTAssertEqual($0 as? ServerURL.Failure, .insecure)
        }
        XCTAssertThrowsError(try ServerURL.normalize("http://127.0.0.1:18900", allowLoopbackHTTP: false))
        XCTAssertEqual(try ServerURL.normalize("http://127.0.0.1:18900", allowLoopbackHTTP: true).absoluteString, "http://127.0.0.1:18900")
        XCTAssertEqual(try ServerURL.normalize("localhost:18900", allowLoopbackHTTP: true).absoluteString, "http://localhost:18900")
        XCTAssertEqual(try ServerURL.normalize("localhost:18900", allowLoopbackHTTP: false).absoluteString, "https://localhost:18900")
    }

    func testAllowsPlainHTTPInsideTheTailnetInAnyBuild() throws {
        for allow in [true, false] {
            XCTAssertEqual(try ServerURL.normalize("http://nino-max.bonito-halosaur.ts.net:18900", allowLoopbackHTTP: allow).absoluteString, "http://nino-max.bonito-halosaur.ts.net:18900")
            XCTAssertEqual(try ServerURL.normalize("http://100.86.50.14:18900", allowLoopbackHTTP: allow).absoluteString, "http://100.86.50.14:18900")
        }
        // Outside the tailnet it still requires HTTPS (including lookalikes of ts.net / 100.x).
        for bad in ["http://evilts.net", "http://ts.net.evil.com", "http://100.63.0.1", "http://100.128.0.1", "http://10.0.0.5", "http://192.168.1.113:18900", "http://100.86.50.14.evil.com"] {
            XCTAssertThrowsError(try ServerURL.normalize(bad, allowLoopbackHTTP: true), bad) { XCTAssertEqual($0 as? ServerURL.Failure, .insecure, bad) }
        }
        XCTAssertTrue(ServerURL.isTailnetHost("a.b.ts.net") && ServerURL.isTailnetHost("100.64.0.1") && ServerURL.isTailnetHost("100.127.255.255"))
    }

    func testRejectsEmptyAndGarbage() {
        XCTAssertThrowsError(try ServerURL.normalize("   ")) { XCTAssertEqual($0 as? ServerURL.Failure, .empty) }
        XCTAssertThrowsError(try ServerURL.normalize("ftp://x.com"))
        XCTAssertThrowsError(try ServerURL.normalize("https://user:pw@x.com"))
    }

    func testProfileURLs() {
        let p = ServerProfile(serverURL: URL(string: "https://x.com")!, email: "a@b.c")
        XCTAssertEqual(p.baseURL.absoluteString, "https://x.com/api")
        XCTAssertEqual(p.rootURL.absoluteString, "https://x.com")
    }
}
