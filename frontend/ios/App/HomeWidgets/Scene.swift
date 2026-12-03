import Foundation

/// The server's answer for one Home widget: `{ "v": 2, "scene": … }`.
struct SceneReply: Decodable {
    let scene: SceneNode

    static func scene(from data: Data) -> SceneNode? {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try? decoder.decode(SceneReply.self, from: data).scene
    }
}

/// The scene nodes a phone widget draws, from the kit's vocabulary (`ui/scene/sceneSpec.ts`). Any
/// other kind decodes as `other` and draws nothing. Tones, formats and variants stay names, so one
/// the widget does not know is drawn plain.
enum SceneNode: Decodable {
    case list(ListNode)
    case metric(MetricNode)
    case progress(ProgressNode)
    case text(TextNode)
    case empty(EmptyNode)
    case stack(StackNode)
    case other

    private enum Keys: String, CodingKey { case kind }

    init(from decoder: Decoder) throws {
        switch try decoder.container(keyedBy: Keys.self).decode(String.self, forKey: .kind) {
        case "list": self = .list(try ListNode(from: decoder))
        case "metric": self = .metric(try MetricNode(from: decoder))
        case "progress": self = .progress(try ProgressNode(from: decoder))
        case "text": self = .text(try TextNode(from: decoder))
        case "empty": self = .empty(try EmptyNode(from: decoder))
        case "stack": self = .stack(try StackNode(from: decoder))
        default: self = .other
        }
    }

    /// A row of more than two, as rows of two: a small widget has no width for more.
    var twoAcross: SceneNode {
        guard case .stack(let stack) = self, stack.direction == "row", stack.children.count > 2 else {
            return self
        }
        let rows = stride(from: 0, to: stack.children.count, by: 2).map { start in
            SceneNode.stack(StackNode(
                direction: "row",
                children: Array(stack.children[start..<min(start + 2, stack.children.count)]),
                gap: stack.gap,
                weights: stack.weights.map { Array($0.dropFirst(start).prefix(2)) }
            ))
        }
        return .stack(StackNode(direction: "column", children: rows, gap: stack.gap))
    }
}

/// An item the scene names, which a card opens.
struct ItemRef: Decodable {
    let communityId: Int
    let kind: String
    let id: Int
}

/// An item reduced to its title and a line about it.
struct Card: Decodable {
    let title: String
    var chips: [String]?
    /// Epoch milliseconds.
    var date: Double?
    /// The date is a calendar day, stored at UTC midnight.
    var dateOnly: Bool?
    /// 0…1.
    var progress: Double?
    var caption: String?
    var tone: String?
    var open: ItemRef?

    /// The line under the title: the date, the caption and the chips.
    var details: String? {
        let parts = [date.map { cardDate($0, dateOnly: dateOnly == true) }, caption].compactMap { $0 }
            + (chips ?? [])
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }
}

/// Cards one under another; `total` is the list's real size when `items` is its first part.
struct ListNode: Decodable {
    let items: [Card]
    var total: Int?
}

struct MetricNode: Decodable {
    let value: Double
    var label: String?
    var format: String?
    var caption: String?
    var tone: String?
}

struct ProgressNode: Decodable {
    let value: Double
    var min: Double?
    var max: Double?
    var target: Double?
    var label: String?
    var caption: String?
    var tone: String?
}

struct TextNode: Decodable {
    let text: String
    var variant: String?
    var tone: String?
}

struct EmptyNode: Decodable {
    var message: String?
}

struct StackNode: Decodable {
    let direction: String
    let children: [SceneNode]
    var gap: String?
    var weights: [Double]?
}

/// A scene's number, formatted as the app formats it (`ui/scene/format.ts`), in the phone's locale.
func formatted(_ value: Double, as format: String?) -> String {
    guard value.isFinite else { return "—" }
    switch format {
    case "percent":
        return value.formatted(.percent.precision(.fractionLength(0...1)))
    case "currency":
        // The app's own fallback when a scene names no currency.
        return value.formatted(.currency(code: "USD").precision(.fractionLength(0)))
    case "compact":
        return value.formatted(.number.notation(.compactName).precision(.fractionLength(0...1)))
    case "duration":
        return duration(value)
    case "date", "date-only":
        let style = Date.FormatStyle(
            date: .abbreviated,
            time: .omitted,
            timeZone: format == "date-only" ? .gmt : .autoupdatingCurrent
        )
        return Date(timeIntervalSince1970: value / 1000).formatted(style)
    default:
        return value.formatted(.number.precision(.fractionLength(0...2)))
    }
}

/// Fit to 0…1.
func clamped(_ fraction: Double) -> Double {
    min(1, max(0, fraction))
}

/// Milliseconds as at most two units, "2d 4h"; zero is "0s".
private func duration(_ milliseconds: Double) -> String {
    var rest = abs(milliseconds)
    var parts: [String] = []
    for (size, unit) in [(86_400_000.0, "d"), (3_600_000, "h"), (60_000, "m"), (1_000, "s")]
    where parts.count < 2 && rest >= size {
        parts.append("\(Int(rest / size))\(unit)")
        rest = rest.truncatingRemainder(dividingBy: size)
    }
    return (milliseconds < 0 ? "-" : "") + (parts.isEmpty ? "0s" : parts.joined(separator: " "))
}

/// A card's date: a calendar day read in UTC, where it is stored, and a moment in the phone's zone.
private func cardDate(_ milliseconds: Double, dateOnly: Bool) -> String {
    let date = Date(timeIntervalSince1970: milliseconds / 1000)
    return dateOnly
        ? date.formatted(Date.FormatStyle(timeZone: .gmt).month(.abbreviated).day())
        : date.formatted(.dateTime.month(.abbreviated).day().hour().minute())
}
