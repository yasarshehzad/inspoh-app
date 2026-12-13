import AppIntents
import AppKit
import SwiftUI
import WidgetKit

// MARK: - What a widget shows (chosen in Edit Widget)

struct SourceEntity: AppEntity {
    let id: String          // "recent", "live", "boards" or "board:<id>"
    let name: String

    static let recent = SourceEntity(id: "recent", name: "Recent saves")
    static let live = SourceEntity(id: "live", name: "Live previews")
    static let boards = SourceEntity(id: "boards", name: "Boards")

    static var typeDisplayRepresentation: TypeDisplayRepresentation = "Show"
    static var defaultQuery = SourceQuery()
    var displayRepresentation: DisplayRepresentation { DisplayRepresentation(title: "\(name)") }
}

struct SourceQuery: EntityQuery {
    private struct Boards: Decodable { struct B: Decodable { let id: Int; let name: String; let count: Int }; let boards: [B] }

    func all() async -> [SourceEntity] {
        let boards = (try? await Inspoh.get("/api/boards", as: Boards.self).boards) ?? []
        return [.recent, .live, .boards] + boards.filter { $0.count > 0 }.map { SourceEntity(id: "board:\($0.id)", name: $0.name) }
    }
    func entities(for identifiers: [String]) async throws -> [SourceEntity] {
        let known = await all()
        return identifiers.compactMap { id in known.first { $0.id == id } }
    }
    func suggestedEntities() async throws -> [SourceEntity] { await all() }
    func defaultResult() async -> SourceEntity? { .recent }
}

struct ConfigIntent: WidgetConfigurationIntent {
    static var title: LocalizedStringResource = "Inspoh"
    static var description = IntentDescription("Choose what this widget shows.")
    @Parameter(title: "Show", default: nil) var source: SourceEntity?
}

// MARK: - Paging (the ‹ › and shuffle buttons)

enum Pager {
    private static let store = UserDefaults.standard
    static func page(_ key: String) -> Int { store.integer(forKey: "page." + key) }
    static func setPages(_ key: String, _ n: Int) {
        store.set(max(1, n), forKey: "pages." + key)
        if page(key) >= n { store.set(0, forKey: "page." + key) }
    }
    static func move(_ key: String, by step: Int) {
        let pages = max(1, store.integer(forKey: "pages." + key))
        let current = page(key)
        var next = (current + step % pages + pages) % pages
        if step == 0, pages > 1 {                      // shuffle: any other page
            next = Int.random(in: 0..<(pages - 1)); if next >= current { next += 1 }
        }
        store.set(next, forKey: "page." + key)
    }
}

struct FlipIntent: AppIntent {
    static var title: LocalizedStringResource = "Flip Inspoh widget"
    static var isDiscoverable = false
    @Parameter(title: "Key") var key: String
    @Parameter(title: "Step") var step: Int
    init() {}
    init(key: String, step: Int) { self.key = key; self.step = step }
    func perform() async throws -> some IntentResult {
        Pager.move(key, by: step)
        return .result()
    }
}

// MARK: - Timeline

struct Tile: Identifiable {
    let id: Int
    let title: String
    let subtitle: String
    let image: NSImage?
    let link: URL
    let live: Bool
}

struct InspohEntry: TimelineEntry {
    let date: Date
    let online: Bool
    let source: SourceEntity
    let key: String
    let page: Int
    let pages: Int
    let tiles: [Tile]
    let headerLink: URL
}

private struct BoardsResponse: Decodable {
    struct Cover: Decodable { let thumb: String?; let clip: String? }
    struct B: Decodable { let id: Int; let name: String; let count: Int; let clips: Int?; let covers: [Cover]? }
    let boards: [B]
}

/// Widget taps open the Inspoh app straight on that item or board.
private func openLink(_ route: String) -> URL { URL(string: "inspoh://open?route=\(route)")! }
private let appLink = URL(string: "inspoh://open")!

private func image(_ path: String?) async -> NSImage? {
    guard let path, let data = await Inspoh.data(path), let img = NSImage(data: data) else { return nil }
    // Widgets have a tight memory budget: keep small bitmaps.
    let target = NSSize(width: 360, height: 360 * img.size.height / max(img.size.width, 1))
    let out = NSImage(size: target)
    out.lockFocus(); img.draw(in: NSRect(origin: .zero, size: target)); out.unlockFocus()
    return out
}

private func perPage(_ family: WidgetFamily) -> Int {
    switch family {
    case .systemSmall: return 1
    case .systemMedium: return 3
    case .systemLarge: return 6
    default: return 8
    }
}

struct Provider: AppIntentTimelineProvider {
    func placeholder(in context: Context) -> InspohEntry {
        InspohEntry(date: .now, online: true, source: .recent, key: "recent", page: 0, pages: 1, tiles: [], headerLink: appLink)
    }

    func snapshot(for configuration: ConfigIntent, in context: Context) async -> InspohEntry {
        await load(configuration.source ?? .recent, family: context.family)
    }

    func timeline(for configuration: ConfigIntent, in context: Context) async -> Timeline<InspohEntry> {
        let entry = await load(configuration.source ?? .recent, family: context.family)
        let next = Calendar.current.date(byAdding: .minute, value: entry.online ? 30 : 5, to: .now)!
        return Timeline(entries: [entry], policy: .after(next))
    }

    func load(_ source: SourceEntity, family: WidgetFamily) async -> InspohEntry {
        let per = perPage(family)
        let key = "\(source.id).\(per)"
        let page = Pager.page(key)
        do {
            var tiles: [Tile] = []
            var total = 0
            var header = appLink
            if source.id == "boards" {
                let boards = try await Inspoh.get("/api/boards", as: BoardsResponse.self).boards.filter { $0.count > 0 }
                total = boards.count
                for b in boards.dropFirst(page * per).prefix(per) {
                    tiles.append(Tile(id: b.id, title: b.name, subtitle: "\(b.count) items",
                                      image: await image(b.covers?.first?.thumb), link: openLink("board/\(b.id)"),
                                      live: (b.clips ?? 0) > 0))
                }
            } else {
                var query = "limit=\(per)&offset=\(page * per)&sort=saved"
                switch source.id {
                case "recent": query += "&media=thumb"; header = openLink("all")
                case "live": query += "&media=clip"; header = openLink("live")
                default:
                    let board = source.id.replacingOccurrences(of: "board:", with: "")
                    query += "&board=\(board)"; header = openLink("board/\(board)")
                }
                let result = try await Inspoh.get("/api/items?" + query, as: Inspoh.ItemPage.self)
                total = result.total
                for item in result.items {
                    tiles.append(Tile(id: item.id, title: item.title ?? item.domain ?? item.url, subtitle: item.domain ?? "",
                                      image: await image(item.thumb), link: openLink("item/\(item.id)"), live: item.clip != nil))
                }
            }
            let pages = max(1, Int((Double(total) / Double(per)).rounded(.up)))
            Pager.setPages(key, pages)
            return InspohEntry(date: .now, online: true, source: source, key: key, page: min(page, pages - 1),
                               pages: pages, tiles: tiles, headerLink: header)
        } catch {
            return InspohEntry(date: .now, online: false, source: source, key: key, page: 0, pages: 1, tiles: [], headerLink: appLink)
        }
    }
}

// MARK: - Views

private let accent = Color(red: 0xc2 / 255, green: 0x41 / 255, blue: 0x0c / 255)

struct Wordmark: View {
    var body: some View {
        HStack(spacing: 0) {
            Text("inspoh")
            Text(".").foregroundStyle(accent)
        }
        .font(.system(size: 14, weight: .heavy, design: .rounded))
    }
}

/// A preview picture with a fixed height, so the widget never grows past its frame.
struct Thumb: View {
    let tile: Tile
    let height: CGFloat
    var body: some View {
        ZStack(alignment: .topTrailing) {
            Rectangle().fill(.quaternary)
            if let img = tile.image {
                Image(nsImage: img)
                    .resizable()
                    // Washed-out glass look while windows cover the desktop, full colour when it's in focus.
                    .widgetAccentedRenderingMode(.desaturated)
                    .aspectRatio(contentMode: .fill)
            } else {
                Text(tile.title).font(.system(size: 10, weight: .medium)).foregroundStyle(.secondary)
                    .lineLimit(4).padding(8).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            }
            if tile.live {
                Text("LIVE").font(.system(size: 7, weight: .bold)).padding(.horizontal, 4).padding(.vertical, 2)
                    .background(accent, in: Capsule()).foregroundStyle(.white).padding(4)
            }
        }
        .frame(maxWidth: .infinity)
        .frame(height: max(20, height))
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
    }
}

struct TileCard: View {
    let tile: Tile
    let height: CGFloat
    var body: some View {
        Link(destination: tile.link) {
            VStack(alignment: .leading, spacing: 3) {
                Thumb(tile: tile, height: height)
                Text(tile.title).font(.system(size: 11, weight: .semibold)).lineLimit(1)
            }
        }
    }
}

struct PagerButtons: View {
    let entry: InspohEntry
    var body: some View {
        HStack(spacing: 2) {
            Button(intent: FlipIntent(key: entry.key, step: -1)) { Image(systemName: "chevron.left") }
            Button(intent: FlipIntent(key: entry.key, step: 0)) { Image(systemName: "shuffle") }
            Button(intent: FlipIntent(key: entry.key, step: 1)) { Image(systemName: "chevron.right") }
        }
        .buttonStyle(.plain)
        .font(.system(size: 10, weight: .semibold))
        .foregroundStyle(.secondary)
        .disabled(entry.pages < 2)
    }
}

struct Offline: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Wordmark()
            Spacer()
            Text("Inspoh isn't running").font(.system(size: 12, weight: .semibold))
            Text("Open the Inspoh app to start it.").font(.system(size: 10)).foregroundStyle(.secondary)
        }.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
    }
}

struct InspohWidgetView: View {
    @Environment(\.widgetFamily) var family
    let entry: InspohEntry

    var header: some View {
        HStack(alignment: .center, spacing: 6) {
            Link(destination: entry.headerLink) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Wordmark()
                    if family != .systemSmall {
                        Text(entry.source.name).font(.system(size: 11, weight: .semibold)).foregroundStyle(.secondary).lineLimit(1)
                    }
                }
            }
            Spacer(minLength: 4)
            if family != .systemSmall, entry.pages > 1 {
                Text("\(entry.page + 1)/\(entry.pages)").font(.system(size: 9, weight: .medium)).foregroundStyle(.tertiary)
            }
            PagerButtons(entry: entry)
        }
        .frame(height: 18)
    }

    var body: some View {
        if !entry.online { Offline() }
        else {
            GeometryReader { geo in
                let h = geo.size.height
                VStack(alignment: .leading, spacing: 8) {
                    header
                    switch family {
                    case .systemSmall:
                        if let t = entry.tiles.first { TileCard(tile: t, height: h - 26 - 18) }
                    case .systemMedium:
                        HStack(spacing: 8) { ForEach(entry.tiles) { TileCard(tile: $0, height: h - 26 - 18) } }
                    default:
                        let cols = family == .systemLarge ? 3 : 4
                        let cell = ((h - 26 - 8 - 2 * 18) / 2).rounded(.down)
                        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: cols), spacing: 8) {
                            ForEach(entry.tiles) { TileCard(tile: $0, height: cell) }
                        }
                    }
                    Spacer(minLength: 0)
                }
            }
        }
    }
}

@main
struct InspohWidget: Widget {
    var body: some WidgetConfiguration {
        AppIntentConfiguration(kind: "InspohWidget", intent: ConfigIntent.self, provider: Provider()) { entry in
            InspohWidgetView(entry: entry).containerBackground(.background, for: .widget)
        }
        .configurationDisplayName("Inspoh")
        .description("Recent saves, live previews or a board. Use ‹ › to flip through and the shuffle button for a surprise.")
        .supportedFamilies([.systemSmall, .systemMedium, .systemLarge, .systemExtraLarge])
    }
}
