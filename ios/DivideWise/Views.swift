import AuthenticationServices
import SwiftUI

struct SignInView: View {
    @EnvironmentObject private var session: Session
    @Environment(\.webAuthenticationSession) private var webAuthenticationSession
    @State private var isWorking = false
    @State private var errorMessage: String?

    var body: some View {
        VStack(spacing: 16) {
            Spacer()
            Image(systemName: "divide.square.fill")
                .font(.system(size: 80))
                .foregroundStyle(.tint)
                .accessibilityHidden(true)
            Text("DivideWise").font(.largeTitle.bold())
            Text("Gastos compartidos con tus amigos").foregroundStyle(.secondary)
            Spacer()
            if let errorMessage {
                Text(errorMessage).font(.callout).foregroundStyle(.red).multilineTextAlignment(.center)
            }
            Button {
                Task { await signIn() }
            } label: {
                Text(isWorking ? "Entrando…" : "Entrar con Google").frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .disabled(isWorking)
        }
        .padding(24)
    }

    private func signIn() async {
        isWorking = true
        errorMessage = nil
        defer { isWorking = false }
        let request = SignInRequest()
        do {
            let callback = try await webAuthenticationSession.authenticate(
                using: request.url, callbackURLScheme: Config.callbackScheme
            )
            try await session.signIn(request, callback: callback)
        } catch let error as ASWebAuthenticationSessionError where error.code == .canceledLogin {
            return
        } catch is GoogleTokenService.SessionExpired {
            errorMessage = "El inicio de sesión expiró. Inténtalo de nuevo."
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}

struct GroupsView: View {
    @EnvironmentObject private var session: Session

    var body: some View {
        NavigationStack {
            Loader(path: "/api/groups") { (groups: [GroupSummary]) in
                List(groups) { group in
                    NavigationLink(value: group) {
                        HStack {
                            Text(group.name)
                            Spacer()
                            BalanceText(balances: group.myBalances, positive: "te deben", negative: "debes")
                        }
                    }
                }
                .overlay {
                    if groups.isEmpty {
                        ContentUnavailableView("Aún no tienes grupos", systemImage: "person.3")
                    }
                }
            }
            .navigationTitle("Grupos")
            .navigationDestination(for: GroupSummary.self) { GroupView(group: $0) }
            .toolbar {
                Button("Cerrar sesión", systemImage: "rectangle.portrait.and.arrow.right") { session.signOut() }
            }
        }
    }
}

struct GroupView: View {
    let group: GroupSummary

    var body: some View {
        Loader(path: "/api/groups/\(group.id)") { (detail: GroupDetail) in
            List {
                Section("Saldos") {
                    ForEach(detail.members) { member in
                        let isMe = member.id == detail.me.id
                        HStack {
                            Text(isMe ? "\(member.displayName) (tú)" : member.displayName)
                            Spacer()
                            BalanceText(
                                balances: member.pending,
                                positive: isMe ? "te deben" : "le deben",
                                negative: isMe ? "debes" : "debe"
                            )
                        }
                    }
                }
                if !detail.suggestedPayments.isEmpty {
                    Section("Pagos sugeridos") {
                        ForEach(detail.suggestedPayments, id: \.self) { payment in
                            HStack {
                                Text("\(detail.name(of: payment.fromMember)) → \(detail.name(of: payment.toMember))")
                                Spacer()
                                Text(formatMoney(payment.amount, payment.currency)).monospacedDigit()
                            }
                        }
                    }
                }
            }
        }
        .navigationTitle(group.name)
        .navigationBarTitleDisplayMode(.inline)
    }
}

struct BalanceText: View {
    let balances: [Balance]
    let positive: String
    let negative: String

    var body: some View {
        VStack(alignment: .trailing) {
            if balances.isEmpty {
                Text("al día").foregroundStyle(.secondary)
            }
            ForEach(balances, id: \.self) { balance in
                Text("\(balance.amount > 0 ? positive : negative) \(formatMoney(abs(balance.amount), balance.currency))")
                    .foregroundStyle(balance.amount > 0 ? Color.green : Color.orange)
                    .monospacedDigit()
            }
        }
        .font(.subheadline)
    }
}

/// Loads a path from the API and shows progress, errors with a retry, and pull to refresh.
struct Loader<Value: Decodable, Content: View>: View {
    @EnvironmentObject private var session: Session
    let path: String
    @ViewBuilder let content: (Value) -> Content
    @State private var value: Value?
    @State private var errorMessage: String?

    var body: some View {
        Group {
            if let value {
                content(value).refreshable { await load() }
            } else if let errorMessage {
                ContentUnavailableView {
                    Label("No se pudo cargar", systemImage: "wifi.exclamationmark")
                } description: {
                    Text(errorMessage)
                } actions: {
                    Button("Reintentar") { Task { await load() } }
                }
            } else {
                ProgressView()
            }
        }
        .task { await load() }
        .alert("No se pudo actualizar", isPresented: .constant(value != nil && errorMessage != nil)) {
            Button("OK") { errorMessage = nil }
        } message: {
            Text(errorMessage ?? "")
        }
    }

    private func load() async {
        do {
            // Not tied to the caller: SwiftUI cancels a refresh when the list redraws.
            value = try await Task { try await session.get(path) as Value }.value
            errorMessage = nil
        } catch is CancellationError {
            return
        } catch is GoogleTokenService.SessionExpired {
            return // the session signed out; the sign-in screen replaces this one
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}
