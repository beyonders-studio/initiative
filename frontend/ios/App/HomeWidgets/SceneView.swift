import SwiftUI
import WidgetKit

/// A placed widget: the Home widget's title over its scene, or why there is nothing to show.
struct SceneEntryView: View {
    let entry: SceneEntry
    @Environment(\.widgetFamily) private var family

    var body: some View {
        Group {
            switch entry.content {
            case .message(let message):
                Note(text: Text(message))
            case .scene(let scene):
                VStack(alignment: .leading, spacing: 6) {
                    header
                    SceneNodeView(node: family == .systemSmall ? scene.twoAcross : scene)
                        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                }
            }
        }
        .widgetURL(tapURL)
        .containerBackground(Palette.background, for: .widget)
    }

    @ViewBuilder private var header: some View {
        let title = Text(verbatim: entry.title ?? "")
            .font(.caption.weight(.semibold))
            .foregroundStyle(Palette.muted)
            .lineLimit(1)
        if family == .systemSmall {
            title
        } else {
            Link(destination: Links.home) { title }
        }
    }

    /// Where a tap lands outside a link: Home, or on a small widget, which has no links of its own,
    /// the item its first card names.
    private var tapURL: URL {
        if family == .systemSmall,
           case .scene(.list(let list)) = entry.content,
           let item = list.items.first?.open,
           let url = Links.item(item) {
            return url
        }
        return Links.home
    }
}

/// One scene node, drawn as the app's renderer draws it (`ui/scene/SceneRenderer.tsx`).
struct SceneNodeView: View {
    let node: SceneNode

    var body: some View {
        switch node {
        case .list(let list):
            ListNodeView(list: list)
        case .metric(let metric):
            MetricNodeView(metric: metric)
        case .progress(let progress):
            ProgressNodeView(progress: progress)
        case .text(let text):
            TextNodeView(text: text)
        case .empty(let empty):
            Note(text: Text(verbatim: empty.message ?? ""))
        case .stack(let stack):
            StackNodeView(stack: stack)
        case .other:
            EmptyView()
        }
    }
}

struct TextNodeView: View {
    let text: TextNode

    var body: some View {
        Text(verbatim: text.text)
            .font(font)
            .foregroundStyle(
                Palette.tone(text.tone) ?? (text.variant == "caption" ? Palette.muted : Palette.foreground)
            )
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var font: Font {
        switch text.variant ?? "" {
        case "heading": return .headline
        case "caption": return .caption2
        default: return .footnote
        }
    }
}

/// Muted words in the middle of the widget.
struct Note: View {
    let text: Text

    var body: some View {
        text
            .font(.footnote)
            .foregroundStyle(Palette.muted)
            .multilineTextAlignment(.center)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// Cards one under another, as many as fit whole, and how many more there are.
struct ListNodeView: View {
    let list: ListNode

    var body: some View {
        let total = max(list.total ?? 0, list.items.count)
        // Every card first, then one fewer each time, so no row is cut through and "N more" counts
        // what is really left out.
        ViewThatFits(in: .vertical) {
            ForEach(Array((0...list.items.count).reversed()), id: \.self) { shown in
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(0..<shown, id: \.self) { index in
                        CardRow(card: list.items[index])
                    }
                    if total > shown {
                        Text("\(total - shown) more")
                            .font(.caption2)
                            .foregroundStyle(Palette.muted)
                    }
                }
            }
        }
    }
}

/// A card as a row: its title, the line about it and a hairline of its progress, with a bar at its
/// edge in its tone. On a medium or large widget it opens its item.
struct CardRow: View {
    let card: Card
    @Environment(\.widgetFamily) private var family

    var body: some View {
        let row = VStack(alignment: .leading, spacing: 1) {
            Text(verbatim: card.title)
                .font(.footnote.weight(.medium))
                .foregroundStyle(Palette.foreground)
                .lineLimit(family == .systemLarge ? 2 : 1)
            if let details = card.details {
                Text(verbatim: details)
                    .font(.caption2)
                    .foregroundStyle(Palette.muted)
                    .lineLimit(1)
            }
            if let progress = card.progress {
                Bar(fraction: progress, color: Palette.accent)
                    .frame(height: 2)
                    .padding(.top, 2)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.leading, 8)
        .overlay(alignment: .leading) {
            RoundedRectangle(cornerRadius: 1.5)
                .fill(Palette.tone(card.tone) ?? Palette.border)
                .frame(width: 3)
        }
        if family != .systemSmall, let item = card.open, let url = Links.item(item) {
            Link(destination: url) { row }
        } else {
            row
        }
    }
}

/// A big number, with its label above and its caption below.
struct MetricNodeView: View {
    let metric: MetricNode

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            if let label = metric.label {
                Text(verbatim: label)
                    .font(.caption2)
                    .foregroundStyle(Palette.muted)
                    .lineLimit(1)
            }
            Text(verbatim: formatted(metric.value, as: metric.format))
                .font(.title2.weight(.bold))
                .foregroundStyle(Palette.tone(metric.tone) ?? Palette.foreground)
                .lineLimit(1)
                .minimumScaleFactor(0.5)
            if let caption = metric.caption {
                Text(verbatim: caption)
                    .font(.caption2)
                    .foregroundStyle(Palette.muted)
                    .lineLimit(1)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
    }
}

/// How far along, as a share of the range, with the goal marked where there is one.
struct ProgressNodeView: View {
    let progress: ProgressNode

    var body: some View {
        let low = progress.min ?? 0
        let span = (progress.max ?? 100) - low
        // A range of nothing reads as complete, as "0 of 0 tasks" does.
        let fraction = span <= 0 ? 1 : clamped((progress.value - low) / span)
        let target: Double? = span <= 0 ? nil : progress.target.map { clamped(($0 - low) / span) }
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                if let label = progress.label {
                    Text(verbatim: label)
                        .font(.footnote.weight(.medium))
                        .lineLimit(1)
                }
                Spacer(minLength: 4)
                Text(verbatim: formatted(fraction, as: "percent"))
                    .font(.footnote.weight(.semibold))
                    .monospacedDigit()
            }
            .foregroundStyle(Palette.foreground)
            Bar(fraction: fraction, target: target, color: Palette.tone(progress.tone) ?? Palette.accent)
                .frame(height: 6)
            if let caption = progress.caption {
                Text(verbatim: caption)
                    .font(.caption2)
                    .foregroundStyle(Palette.muted)
                    .lineLimit(1)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
    }
}

/// A track in a light step of its colour, filled to `fraction`, with a goal marked where one is given.
struct Bar: View {
    let fraction: Double
    var target: Double?
    let color: Color

    var body: some View {
        GeometryReader { geometry in
            let width = geometry.size.width
            ZStack(alignment: .leading) {
                Capsule().fill(color.opacity(0.18))
                Capsule().fill(color).frame(width: width * clamped(fraction))
                if let target {
                    Rectangle()
                        .fill(Palette.foreground.opacity(0.7))
                        .frame(width: 2)
                        .offset(x: width * target - 1)
                }
            }
        }
    }
}

/// Children side by side or one under another, sharing the room by their weights.
struct StackNodeView: View {
    let stack: StackNode

    var body: some View {
        let across = stack.direction == "row"
        let weights = self.weights
        let sum = weights.reduce(0, +)
        GeometryReader { geometry in
            let length = across ? geometry.size.width : geometry.size.height
            let room = max(0, length - gap * CGFloat(max(0, weights.count - 1)))
            let layout = across ? AnyLayout(HStackLayout(spacing: gap)) : AnyLayout(VStackLayout(spacing: gap))
            layout {
                ForEach(stack.children.indices, id: \.self) { index in
                    let share = sum > 0 ? room * CGFloat(weights[index] / sum) : 0
                    SceneNodeView(node: stack.children[index])
                        .frame(
                            width: across ? share : geometry.size.width,
                            height: across ? geometry.size.height : share
                        )
                }
            }
        }
    }

    private var gap: CGFloat {
        switch stack.gap ?? "" {
        case "none": return 0
        case "sm": return 4
        default: return 8
        }
    }

    /// A weight for each child: the one the scene gives, else 1.
    private var weights: [Double] {
        stack.children.indices.map { index in
            guard let weights = stack.weights, index < weights.count else { return 1 }
            return max(0, weights[index])
        }
    }
}

/// The app's links, which it routes to its own pages: `initiative://open/<path>`.
enum Links {
    static let home = URL(string: "initiative://open/")!

    static func item(_ item: ItemRef) -> URL? {
        let kind = item.kind.replacingOccurrences(of: "_", with: "-")
        return URL(string: "initiative://open/c/\(item.communityId)/go/\(kind)/\(item.id)")
    }
}

/// The app's theme colours in sRGB, light and dark: the tokens in `frontend/src/ui/styles.css`
/// and, for the positive, negative and warning tones, the colours the app's scene text uses
/// (`ui/scene/tone.ts`), which read as text and as bars alike.
enum Palette {
    static let background = color(0xFFFFFF, 0x020618)
    static let foreground = color(0x020618, 0xF8FAFC)
    static let muted = color(0x62748E, 0x90A1B9)
    static let border = color(0xE2E8F0, 0x1B1F2F)
    static let accent = color(0x0F172B, 0xE2E8F0)

    private static let tones: [String: Color] = [
        "accent": accent,
        "positive": color(0x00A63E, 0x05DF72),
        "negative": color(0xE7000B, 0xFF6467),
        "warning": color(0xD08700, 0xFDC700),
        "neutral": foreground,
        "muted": muted,
        "series-1": color(0xF54900, 0x1447E6),
        "series-2": color(0x009689, 0x00BC7D),
        "series-3": color(0x104E64, 0xFE9A00),
        "series-4": color(0xFFB900, 0xAD46FF),
        "series-5": color(0xFE9A00, 0xFF2056),
    ]

    /// A scene's tone by name; nil for none, or for one this widget does not know.
    static func tone(_ name: String?) -> Color? {
        name.flatMap { tones[$0] }
    }

    private static func color(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(uiColor: UIColor { $0.userInterfaceStyle == .dark ? Palette.rgb(dark) : Palette.rgb(light) })
    }

    private static func rgb(_ hex: UInt32) -> UIColor {
        UIColor(
            red: CGFloat((hex >> 16) & 0xFF) / 255,
            green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255,
            alpha: 1
        )
    }
}
