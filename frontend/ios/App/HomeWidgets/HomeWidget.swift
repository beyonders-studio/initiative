import SwiftUI
import WidgetKit

/// The home-screen widget: one of the person's Home widgets, chosen in the widget's edit sheet and
/// drawn from the scene the server returns for it.
@main
struct HomeWidget: Widget {
    var body: some WidgetConfiguration {
        AppIntentConfiguration(kind: "Initiative", intent: HomeWidgetIntent.self, provider: SceneProvider()) { entry in
            SceneEntryView(entry: entry)
        }
        .configurationDisplayName("Initiative")
        .description("One of your Home widgets")
        .supportedFamilies([.systemSmall, .systemMedium, .systemLarge])
    }
}

/// What a placed widget shows: a Home widget's scene under its title, or why there is none.
struct SceneEntry: TimelineEntry {
    enum Content {
        case scene(SceneNode)
        case message(LocalizedStringResource)
    }

    var date = Date.now
    var title: String?
    let content: Content
}

/// Asks the server for the chosen Home widget's scene, keeps it for when the phone is offline, and
/// asks again in half an hour. The app has every widget draw again whenever it hands over new
/// Home widgets.
struct SceneProvider: AppIntentTimelineProvider {
    func placeholder(in context: Context) -> SceneEntry {
        // WidgetKit draws a placeholder redacted, so these words are never read.
        let card = Card(title: "Initiative")
        return SceneEntry(title: "Initiative", content: .scene(.list(ListNode(items: [card, card, card]))))
    }

    func snapshot(for configuration: HomeWidgetIntent, in context: Context) async -> SceneEntry {
        await entry(for: configuration, rows: Self.rows(context.family))
    }

    func timeline(for configuration: HomeWidgetIntent, in context: Context) async -> Timeline<SceneEntry> {
        let current = await entry(for: configuration, rows: Self.rows(context.family))
        return Timeline(entries: [current], policy: .after(current.date.addingTimeInterval(30 * 60)))
    }

    private func entry(for configuration: HomeWidgetIntent, rows: Int) async -> SceneEntry {
        // Read once: the answer is kept only while these are still the Home widgets on offer.
        let handed = WidgetStore.entries
        let entries = WidgetEntry.decode(handed)
        guard let server = WidgetStore.server, let first = entries.first else {
            return SceneEntry(content: .message("Open Initiative to finish setting up widgets"))
        }
        // The chosen Home widget as the app last handed it over, since its query may have changed.
        let chosenID = configuration.widget?.id ?? first.entityID
        guard let chosen = entries.first(where: { $0.entityID == chosenID }) else {
            return SceneEntry(content: .message("This widget was removed from Home"))
        }
        if WidgetStore.off {
            return SceneEntry(content: .message("Phone widgets are off on this server"))
        }
        guard let key = WidgetStore.key else {
            return SceneEntry(content: .message("Open Initiative to sign in"))
        }
        let kept = "\(chosenID) \(rows)"
        if let request = Self.request(for: chosen, server: server, key: key, rows: rows),
           let reply = try? await Self.session.data(for: request) {
            switch (reply.1 as? HTTPURLResponse)?.statusCode ?? 0 {
            case 401, 403:
                // Every placed widget asks the person to sign in, not only this one.
                if WidgetStore.refuse(key: key) { WidgetCenter.shared.reloadAllTimelines() }
                return SceneEntry(content: .message("Open Initiative to sign in"))
            case 200:
                if let scene = SceneReply.scene(from: reply.0) {
                    WidgetStore.keep(scene: reply.0, as: kept, key: key, entries: handed)
                    return SceneEntry(title: chosen.title, content: .scene(scene))
                }
            default:
                break
            }
        }
        if WidgetStore.refused {
            return SceneEntry(content: .message("Open Initiative to sign in"))
        }
        // Offline, or no answer it can draw: the last scene this widget drew, if any.
        let last = WidgetStore.keptScene(kept, key: key).flatMap(SceneReply.scene(from:))
        return SceneEntry(title: chosen.title, content: .scene(last ?? .empty(EmptyNode())))
    }

    /// How many rows each size asks for. A list draws as many of them as fit.
    private static func rows(_ family: WidgetFamily) -> Int {
        switch family {
        case .systemSmall: return 3
        case .systemLarge: return 9
        default: return 4
        }
    }

    /// `GET {server}/me/widgets/{type}` with the Home widget's query, the rows to return and the
    /// phone's zone, read with the device's key.
    private static func request(for entry: WidgetEntry, server: String, key: String, rows: Int) -> URLRequest? {
        guard let base = URL(string: server),
              var components = URLComponents(
                  url: base.appending(path: "me/widgets").appending(path: entry.type),
                  resolvingAgainstBaseURL: false
              )
        else {
            return nil
        }
        let pairs: [(String, String)] = entry.query.flatMap { parameter in
            parameter.value.values.map { (parameter.key, $0) }
        } + [("limit", String(rows)), ("tz", TimeZone.current.identifier)]
        components.percentEncodedQuery = pairs
            .map { "\(encoded($0.0))=\(encoded($0.1))" }
            .joined(separator: "&")
        guard let url = components.url else { return nil }
        var request = URLRequest(url: url)
        request.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        return request
    }

    /// Query text percent-encoded, `+`, `&` and `=` included, so it reaches the server as written.
    private static func encoded(_ text: String) -> String {
        text.addingPercentEncoding(withAllowedCharacters: queryText) ?? text
    }

    private static let queryText = CharacterSet.urlQueryAllowed.subtracting(CharacterSet(charactersIn: "+&="))

    /// Nothing fetched is cached on disk or sets a cookie, and a request gives up after 15 seconds:
    /// the system may stop the extension at any moment.
    private static let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 15
        return URLSession(configuration: configuration)
    }()
}
