// Lexical document export template. All data arrives as ONE json string via
// sys.inputs (never interpolated into this source) — user text stays data.
// Referenced images are staged by the backend under assets/ in the compile
// root; the payload's image blocks name them by file.
#import "_common.typ": page_setup, render_blocks

#let payload = json(bytes(sys.inputs.at("data", default: "{}")))
#show: page_setup.with(payload)

// The document's theme colors, by role; a payload without a theme draws in
// the text color. Its fonts are left to Outfit, the one font bundled.
#let colors = payload.at("theme", default: (:)).at("colors", default: (:))
#let blocks = payload.at("blocks", default: ())

// The file's name heads the page, unless the document opens with a title of
// its own.
#let title = payload.at("title", default: "")
#if title != "" and blocks.at(0, default: (:)).at("type", default: none) != "title" [
  #text(size: 18pt, weight: "bold", title)
  #let subtitle = payload.at("subtitle", default: "")
  #if subtitle != "" [
    #v(2pt)
    #text(size: 9pt, fill: luma(100), subtitle)
  ]
  #v(10pt)
]

#render_blocks(blocks, colors: colors)
