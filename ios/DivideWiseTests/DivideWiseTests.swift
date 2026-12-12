import XCTest
@testable import DivideWise

final class DivideWiseTests: XCTestCase {
    func testPKCEChallengeMatchesRFC7636Example() {
        XCTAssertEqual(
            SignInRequest.challenge(for: "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        )
    }

    func testCallbackRequiresMatchingState() throws {
        let request = SignInRequest()
        let good = URL(string: "\(Config.redirectURI)?state=\(request.state)&code=4%2Fabc")!
        XCTAssertEqual(try request.code(from: good), "4/abc")
        XCTAssertThrowsError(try request.code(from: URL(string: "\(Config.redirectURI)?state=other&code=x")!))
        XCTAssertThrowsError(try request.code(from: URL(string: "\(Config.redirectURI)?state=\(request.state)&error=access_denied")!))
    }

    func testCallbackScheme() {
        XCTAssertEqual(
            Config.callbackScheme, "com.googleusercontent.apps.316948282598-8bstp42lm1c788vdjo0ofd7pq3mgjhog"
        )
    }

    func testJWTExpiration() {
        let payload = Data(#"{"exp":1700000000}"#.utf8).base64EncodedString().replacingOccurrences(of: "=", with: "")
        XCTAssertEqual(expiration(ofJWT: "h.\(payload).s"), Date(timeIntervalSince1970: 1_700_000_000))
        XCTAssertNil(expiration(ofJWT: "not-a-jwt"))
    }

    func testDecodesGroups() throws {
        let json = #"""
        [{"id":"g1","name":"Viaje","currency":"CLP","created_at":"2026-12-01T00:00:00+00:00","my_member_id":"m1",
          "my_balances":[{"currency":"CLP","amount":-3500},{"currency":"USD","amount":12.5}]},
         {"id":"g2","name":"Casa","currency":"CLP","created_at":"2026-11-01T00:00:00+00:00","my_member_id":"m9","my_balances":[]}]
        """#
        let groups = try APIDecoder.decode([GroupSummary].self, from: Data(json.utf8))
        XCTAssertEqual(groups.map(\.name), ["Viaje", "Casa"])
        XCTAssertEqual(groups[0].myBalances[1], Balance(currency: "USD", amount: Decimal(string: "12.5")!))
    }

    func testDecodesGroupDetail() throws {
        let json = #"""
        {"group":{"id":"g1","name":"Viaje","currency":"CLP"},"me":{"id":"m1","user_id":"u1"},
         "members":[
          {"id":"m1","display_name":"Ana","email":null,"balances":[
            {"currency":"CLP","balance":-3500,"total_paid":0,"total_share":3500},
            {"currency":"USD","balance":0,"total_paid":0,"total_share":0}]},
          {"id":"m2","display_name":"Beto","email":"b@example.com","balances":[
            {"currency":"CLP","balance":3500,"total_paid":7000,"total_share":3500}]}],
         "suggested_payments":[{"from_member":"m1","to_member":"m2","amount":3500,"currency":"CLP"}]}
        """#
        let detail = try APIDecoder.decode(GroupDetail.self, from: Data(json.utf8))
        XCTAssertEqual(detail.members[0].pending, [Balance(currency: "CLP", amount: -3500)])
        XCTAssertEqual(detail.name(of: detail.suggestedPayments[0].toMember), "Beto")
    }
}
