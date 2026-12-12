import CryptoKit
import Foundation

enum Config {
    static let apiURL = URL(string: "https://dividewise-316948282598.us-central1.run.app")!
    /// OAuth client of type iOS. It has no secret: PKCE protects the sign-in.
    static let clientID = "316948282598-8bstp42lm1c788vdjo0ofd7pq3mgjhog.apps.googleusercontent.com"
    /// The web client IAP uses. ID tokens must be issued for it (`audience`), or IAP rejects them.
    static let iapClientID = "316948282598-uv5unbh81ogi8qk25klgmc51v6qgeer1.apps.googleusercontent.com"
    /// Google returns to the app through the reversed client ID.
    static let callbackScheme = clientID.split(separator: ".").reversed().joined(separator: ".")
    static let redirectURI = "\(callbackScheme):/oauth2redirect"
}

struct AppError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

/// One sign-in attempt: the URL to open, and how to read what Google sends back.
struct SignInRequest {
    let verifier = randomString()
    let state = randomString()

    var url: URL {
        var parts = URLComponents(string: "https://accounts.google.com/o/oauth2/v2/auth")!
        parts.percentEncodedQuery = formEncode([
            "client_id": Config.clientID,
            "redirect_uri": Config.redirectURI,
            "response_type": "code",
            "scope": "openid email",
            "code_challenge": Self.challenge(for: verifier),
            "code_challenge_method": "S256",
            "state": state,
            "audience": Config.iapClientID,
        ])
        return parts.url!
    }

    func code(from callback: URL) throws -> String {
        let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems ?? []
        func value(_ name: String) -> String? { items.first { $0.name == name }?.value }
        guard value("state") == state else {
            throw AppError(message: "La respuesta de Google no corresponde a este inicio de sesión.")
        }
        guard let code = value("code") else {
            throw AppError(message: "Google no completó el inicio de sesión.")
        }
        return code
    }

    static func challenge(for verifier: String) -> String {
        base64URL(Data(SHA256.hash(data: Data(verifier.utf8))))
    }
}

struct GoogleTokens: Decodable {
    let idToken: String
    let refreshToken: String?
}

enum GoogleTokenService {
    /// The refresh token no longer works (revoked or expired): the user must sign in again.
    struct SessionExpired: Error {}

    static func exchange(code: String, verifier: String) async throws -> GoogleTokens {
        try await request([
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": Config.redirectURI,
        ])
    }

    static func refresh(_ refreshToken: String) async throws -> GoogleTokens {
        try await request(["grant_type": "refresh_token", "refresh_token": refreshToken])
    }

    private static func request(_ fields: [String: String]) async throws -> GoogleTokens {
        var request = URLRequest(url: URL(string: "https://oauth2.googleapis.com/token")!)
        request.httpMethod = "POST"
        request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        let common = ["client_id": Config.clientID, "audience": Config.iapClientID]
        request.httpBody = Data(formEncode(fields.merging(common) { field, _ in field }).utf8)

        let (data, response) = try await URLSession.shared.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200 else {
            struct Failure: Decodable { let error: String }
            if (try? JSONDecoder().decode(Failure.self, from: data))?.error == "invalid_grant" {
                throw SessionExpired()
            }
            throw AppError(message: "Google rechazó la sesión (error \(status)).")
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(GoogleTokens.self, from: data)
    }
}

/// When a JWT expires. The server verifies the token; the app only needs to know when to renew it.
func expiration(ofJWT token: String) -> Date? {
    struct Claims: Decodable { let exp: TimeInterval }
    let parts = token.split(separator: ".")
    guard parts.count == 3 else { return nil }
    var payload = parts[1].replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
    payload += String(repeating: "=", count: (4 - payload.count % 4) % 4)
    guard let data = Data(base64Encoded: payload),
          let claims = try? JSONDecoder().decode(Claims.self, from: data) else { return nil }
    return Date(timeIntervalSince1970: claims.exp)
}

func formEncode(_ fields: [String: String]) -> String {
    let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
    return fields.sorted { $0.key < $1.key }
        .map { "\($0.key)=\($0.value.addingPercentEncoding(withAllowedCharacters: allowed)!)" }
        .joined(separator: "&")
}

private func base64URL(_ data: Data) -> String {
    data.base64EncodedString()
        .replacingOccurrences(of: "+", with: "-")
        .replacingOccurrences(of: "/", with: "_")
        .replacingOccurrences(of: "=", with: "")
}

/// 256 random bits. `SystemRandomNumberGenerator` is cryptographically secure on Apple platforms.
private func randomString() -> String {
    base64URL(Data((0..<32).map { _ in UInt8.random(in: .min ... .max) }))
}
