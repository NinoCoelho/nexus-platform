import XCTest
@testable import Nexus

final class DeepLinkTests: XCTestCase {
    func testPushPayloadAndURLRoundTrip() {
        let server = UUID()
        let link = DeepLink(userInfo: ["session_id": "s1", "bot_id": "p1", "server_ref": server.uuidString])
        XCTAssertEqual(link, DeepLink(server: server, session: "s1", bot: "p1"))
        XCTAssertEqual(DeepLink(url: link!.url), link)
        XCTAssertNil(DeepLink(userInfo: ["kind": "shared_access_change"]))
        XCTAssertNil(DeepLink(url: URL(string: "nexusplatform://other?session=s1")!))
        XCTAssertNil(DeepLink(userInfo: ["session_id": "s1", "bot_id": ""])!.bot)
    }

    /// The gateway's `content-state` (push_turns.py) must decode as is.
    func testContentStateDecodesGatewayPayload() throws {
        let data = Data(#"{"status":"needsInput","tool":""}"#.utf8)
        let state = try JSONDecoder().decode(TurnActivityAttributes.ContentState.self, from: data)
        XCTAssertEqual(state.status, "needsInput")
    }
}
