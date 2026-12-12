import Foundation

/// The signed-in user: keeps a valid ID token and calls the DivideWise API with it.
@MainActor
final class Session: ObservableObject {
    @Published private(set) var isSignedIn: Bool

    private var refreshToken: String?
    private var idToken: String?
    private var renewal: Task<String, Error>?

    init() {
        refreshToken = Keychain.load()
        isSignedIn = refreshToken != nil
    }

    func signIn(_ request: SignInRequest, callback: URL) async throws {
        let tokens = try await GoogleTokenService.exchange(code: request.code(from: callback), verifier: request.verifier)
        guard let newRefreshToken = tokens.refreshToken else {
            throw AppError(message: "Google no entregó una sesión renovable.")
        }
        try Keychain.save(newRefreshToken)
        refreshToken = newRefreshToken
        idToken = tokens.idToken
        isSignedIn = true
    }

    func signOut() {
        Keychain.delete()
        renewal?.cancel()
        renewal = nil
        refreshToken = nil
        idToken = nil
        isSignedIn = false
    }

    func get<T: Decodable>(_ path: String) async throws -> T {
        var (data, status) = try await send(path, token: try await validToken())
        if status == 401 {
            idToken = nil
            (data, status) = try await send(path, token: try await validToken())
        }
        switch status {
        case 200:
            return try APIDecoder.decode(T.self, from: data)
        case 401:
            throw AppError(message: "No se pudo validar tu sesión. Cierra sesión y vuelve a entrar.")
        case 403:
            throw AppError(message: "Tu cuenta no tiene acceso a DivideWise.")
        default:
            throw AppError(message: "DivideWise no respondió bien (error \(status)).")
        }
    }

    private func send(_ path: String, token: String) async throws -> (Data, Int) {
        var request = URLRequest(url: Config.apiURL.appending(path: path))
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        let (data, response) = try await URLSession.shared.data(for: request)
        return (data, (response as? HTTPURLResponse)?.statusCode ?? 0)
    }

    /// The current ID token, renewed when it has under a minute left. Simultaneous calls share one renewal.
    private func validToken() async throws -> String {
        if let idToken, let expires = expiration(ofJWT: idToken), expires.timeIntervalSinceNow > 60 {
            return idToken
        }
        if let renewal { return try await renewal.value }
        guard let refreshToken else { throw GoogleTokenService.SessionExpired() }

        let task = Task { try await GoogleTokenService.refresh(refreshToken).idToken }
        renewal = task
        do {
            let token = try await task.value
            // Ignore the result if the user signed out meanwhile.
            guard self.refreshToken == refreshToken else { throw CancellationError() }
            idToken = token
            renewal = nil
            return token
        } catch {
            if self.refreshToken == refreshToken {
                renewal = nil
                if error is GoogleTokenService.SessionExpired { signOut() }
            }
            throw error
        }
    }
}
