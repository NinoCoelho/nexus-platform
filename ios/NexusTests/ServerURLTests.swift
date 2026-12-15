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
