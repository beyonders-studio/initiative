import AppIntents
import WidgetKit

/// One of the person's Home widgets, as the app hands it over: the Home view it sits on, its id,
/// type and title there, and the query that asks the server for its content.
struct WidgetEntry: Decodable {
    let view: String
    let viewName: String
    let id: String
    let type: String
    let title: String
    let query: [String: QueryValues]

    /// What a placed widget keeps as its choice: an id unique across Home views.
    var entityID: String { "\(view)/\(id)" }

    /// The Home widgets the app last handed over.
    static var stored: [WidgetEntry] { decode(WidgetStore.entries) }

    /// The Home widgets in a list the app handed over.
    static func decode(_ data: Data?) -> [WidgetEntry] {
        guard let data else { return [] }
        return (try? JSONDecoder().decode([WidgetEntry].self, from: data)) ?? []
    }
}

/// A query parameter's values: a string is one value, and an array repeats the parameter.
struct QueryValues: Decodable {
    let values: [String]

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let many = try? container.decode([String].self) {
            values = many
        } else {
            values = [try container.decode(String.self)]
        }
    }
}

/// A Home widget as the widget's edit sheet offers it.
struct HomeWidgetEntity: AppEntity {
    static var typeDisplayRepresentation: TypeDisplayRepresentation {
        TypeDisplayRepresentation(name: "Home widget")
    }

    static var defaultQuery: HomeWidgetQuery { HomeWidgetQuery() }

    let id: String
    let name: LocalizedStringResource

    var displayRepresentation: DisplayRepresentation { DisplayRepresentation(title: name) }

    init(_ entry: WidgetEntry) {
        id = entry.entityID
        name = "\(entry.title) · \(entry.viewName)"
    }

    /// A choice whose Home widget has gone from Home: the placed widget still names it, and says so.
    init(removed id: String) {
        self.id = id
        name = "This widget was removed from Home"
    }
}

/// The Home widgets the app last handed over, read from the App Group, never the network.
struct HomeWidgetQuery: EntityQuery {
    func entities(for identifiers: [String]) async throws -> [HomeWidgetEntity] {
        let stored = WidgetEntry.stored
        return identifiers.map { id in
            stored.first { $0.entityID == id }.map(HomeWidgetEntity.init(_:))
                ?? HomeWidgetEntity(removed: id)
        }
    }

    func suggestedEntities() async throws -> [HomeWidgetEntity] {
        WidgetEntry.stored.map(HomeWidgetEntity.init(_:))
    }

    /// A widget just placed shows the first Home widget until another is chosen.
    func defaultResult() async -> HomeWidgetEntity? {
        WidgetEntry.stored.first.map(HomeWidgetEntity.init(_:))
    }
}

/// The widget's configuration: which Home widget it shows.
struct HomeWidgetIntent: WidgetConfigurationIntent {
    static var title: LocalizedStringResource { "Initiative" }
    static var description: IntentDescription { IntentDescription("One of your Home widgets") }

    @Parameter(title: "Choose a Home widget")
    var widget: HomeWidgetEntity?
}
