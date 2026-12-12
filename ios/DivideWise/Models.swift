import Foundation

struct Balance: Decodable, Hashable {
    let currency: String
    let amount: Decimal
}

struct GroupSummary: Decodable, Identifiable, Hashable {
    let id: String
    let name: String
    /// Only currencies with something pending; empty means settled up.
    let myBalances: [Balance]
}

struct GroupDetail: Decodable {
    struct Me: Decodable { let id: String }

    struct Member: Decodable, Identifiable {
        struct MemberBalance: Decodable {
            let currency: String
            let balance: Decimal
        }

        let id: String
        let displayName: String
        let balances: [MemberBalance]

        var pending: [Balance] {
            balances.filter { $0.balance != 0 }.map { Balance(currency: $0.currency, amount: $0.balance) }
        }
    }

    struct Payment: Decodable, Hashable {
        let fromMember: String
        let toMember: String
        let amount: Decimal
        let currency: String
    }

    let me: Me
    let members: [Member]
    let suggestedPayments: [Payment]

    func name(of memberID: String) -> String {
        members.first { $0.id == memberID }?.displayName ?? "—"
    }
}

enum APIDecoder {
    static func decode<T: Decodable>(_ type: T.Type, from data: Data) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        do {
            return try decoder.decode(type, from: data)
        } catch {
            throw AppError(message: "DivideWise envió una respuesta que la app no entiende.")
        }
    }
}

func formatMoney(_ amount: Decimal, _ currency: String) -> String {
    amount.formatted(.currency(code: currency).locale(Locale(identifier: "es_CL")))
}
