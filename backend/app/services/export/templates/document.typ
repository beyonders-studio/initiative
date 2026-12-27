// Lexical document export template: the document as the editor's Page
// layout shows it. All data arrives as ONE json string via
// sys.inputs (never interpolated into this source) — user text stays data.
// Referenced images are staged by the backend under assets/ in the compile
// root; the payload's image blocks name them by file.
#import "_common.typ": font_of, layers, margin_at, page_setup, payload, px, render_blocks, render_note, text_height, text_width

#show: page_setup.with(payload, report: false)

// The document's theme: its colors by role and its heading and body fonts.
// A payload without one draws in the text color and in Outfit.
#let theme = payload.at("theme", default: (:))
#let fonts = theme.at("fonts", default: (:))
#let is_part(b) = b.at("type", default: "") == "headerfooter"
#let blocks = payload.at("blocks", default: ()).filter(b => not is_part(b))
#let parts = payload.at("blocks", default: ()).filter(is_part)

// The document in its body font.
#set text(font: font_of(fonts.at("body", default: "Outfit")))

// Its footnotes, laid out as Page layout does (`OVER_NOTES` and `OVER_NOTE` in
// `page-flow.ts`, change them together): each kept whole at the foot of its
// page, under a line.
#set footnote.entry(
  clearance: 9 * px,
  separator: block(height: 8 * px, width: 100%, line(length: 192 * px, stroke: 1 * px)),
  gap: 4 * px,
  indent: 0pt,
)
#set super(size: 0.75em, typographic: false)
#show super: set text(top-edge: "baseline", bottom-edge: "baseline")
#show footnote.entry: it => block(breakable: false, width: 100%, it.note.body)
#show <footnote>: it => context {
  let number = counter(footnote).get().first() + 1
  footnote(render_note(str(number), it.value, theme: theme))
}

// The document's own headers and footers, laid out as Page layout does
// (`page-flow.ts`, change them together): half an inch from the page's edge,
// each on the pages it is for, a tall one taking its room from the text, up to
// a third of the page, and cut off past that.
#let edge = 36pt
#let headed(body) = context {
  let own = payload.at("page", default: (:))
  let first_page = own.at("titlePg", default: false)
  let even_pages = own.at("evenAndOddHeaders", default: false)
  let start = own.at("pgNumType", default: (start: 1)).start
  let (width, most) = (text_width(), text_height() / 3)
  let margins = (top: margin_at("top"), right: margin_at("right"), bottom: margin_at("bottom"), left: margin_at("left"))
  // One is on many pages, so its headings are no bookmarks.
  let draw(part, pages) = {
    let found = parts.find(b => b.part == part and b.pages == pages)
    if found != none {
      block(width: width, {
        set heading(outlined: false, bookmarked: false)
        // A table that ends one needs no space for what follows it.
        let blocks = found.blocks
        if blocks.len() > 0 { blocks.last().insert("ends", true) }
        render_blocks(blocks, theme: theme)
      })
    }
  }
  let margin_of(part) = margins.at(if part == "header" { "top" } else { "bottom" })
  let fitted(part, pages) = {
    let drawn = draw(part, pages)
    let tallest = calc.max(0pt, margin_of(part) - edge + most)
    if drawn != none and measure(drawn).height > tallest {
      block(height: tallest, clip: true, drawn)
    } else { drawn }
  }
  let room(part, pages) = {
    let drawn = draw(part, pages)
    if drawn == none { return 0pt }
    let over = edge + measure(drawn).height - margin_of(part)
    calc.min(calc.max(0pt, over), most)
  }
  // Pages after the first leave room for the taller of theirs.
  let others(part) = calc.max(room(part, "default"), if even_pages { room(part, "even") } else { 0pt })
  let (above, below) = (others("header"), others("footer"))
  set page(
    margin: (..margins, top: margins.top + above, bottom: margins.bottom + below),
    background: {
      layers(false)
      context {
        let index = here().page() - 1
        let pages = if first_page and index == 0 { "first" } else if even_pages and calc.even(start + index) { "even" } else { "default" }
        place(top + left, dx: margins.left, dy: edge, fitted("header", pages))
        place(bottom + left, dx: margins.left, dy: -edge, fitted("footer", pages))
      }
    },
  )
  if first_page {
    // The first page's own take more or less of it.
    let (head, foot) = (room("header", "first") - above, room("footer", "first") - below)
    if head != 0pt { v(head) }
    if foot > 0pt { place(bottom, float: true, clearance: 0pt, block(height: foot)) }
  }
  body
}
#show: body => if parts.len() > 0 { headed(body) } else { body }

#render_blocks(blocks, theme: theme)
