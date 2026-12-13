import Foundation

enum Inspoh {
    static let base = URL(string: "http://127.0.0.1:3434")!

    struct Board: Decodable { let id: Int; let name: String }
    struct Item: Decodable, Identifiable {
        let id: Int
        let url: String
        let title: String?
        let domain: String?
        let thumb: String?
        let clip: String?
        let boards: [Board]?
    }
    struct ItemPage: Decodable { let items: [Item]; let total: Int }
    struct Counts: Decodable { let items: Int; let boards: Int; let clips: Int?; let needsReview: Int? }
    struct Status: Decodable { let counts: Counts }

    static func get<T: Decodable>(_ path: String, as: T.Type) async throws -> T {
        var req = URLRequest(url: URL(string: path, relativeTo: base)!, timeoutInterval: 6)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        let (data, res) = try await URLSession.shared.data(for: req)
        guard (res as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return try JSONDecoder().decode(T.self, from: data)
    }

    static func data(_ path: String) async -> Data? {
        guard let url = URL(string: path, relativeTo: base) else { return nil }
        return try? await URLSession.shared.data(from: url).0
    }

    /// inspoh://open?route=all  →  http://127.0.0.1:3434/#/all
    static func pageURL(for link: URL?) -> URL {
        guard let link, link.scheme == "inspoh",
              let route = URLComponents(url: link, resolvingAgainstBaseURL: false)?
                .queryItems?.first(where: { $0.name == "route" })?.value,
              route.range(of: #"^[a-z]+(/\d+)?$"#, options: .regularExpression) != nil
        else { return URL(string: "/", relativeTo: base)!.absoluteURL }
        return URL(string: "/#/" + route, relativeTo: base)!.absoluteURL
    }
}
