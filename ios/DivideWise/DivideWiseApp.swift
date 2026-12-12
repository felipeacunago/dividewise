import SwiftUI

@main
struct DivideWiseApp: App {
    @StateObject private var session = Session()

    var body: some Scene {
        WindowGroup {
            Group {
                if session.isSignedIn {
                    GroupsView()
                } else {
                    SignInView()
                }
            }
            .environmentObject(session)
            .environment(\.locale, Locale(identifier: "es_CL"))
        }
    }
}
