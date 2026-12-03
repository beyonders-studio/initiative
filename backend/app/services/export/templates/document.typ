// Lexical document export template. All data arrives as ONE json string via
// sys.inputs (never interpolated into this source) — user text stays data.
// Referenced images are staged by the backend under assets/ in the compile
// root; the payload's image blocks name them by file.
#let payload = json(bytes(sys.inputs.at("data", default: "{}")))

// Who exported the file and when: document metadata, not printed on the page.
#let exported = payload.at("exported", default: (:))
#set document(
  author: exported.at("by", default: ()),
  date: if "date" in exported { datetime(..exported.date) } else { auto },
)
#let blocks = payload.at("blocks", default: ())

#set page(
  paper: "a4",
  margin: (x: 1.8cm, y: 2cm),
  header: context {
    // Guild brand band: name on the left, larger icon top-right, repeated on
    // every page. Absent when no brand is supplied, so it stays inert.
    let brand = payload.at("brand", default: none)
    if brand != none {
      let icon = brand.at("icon", default: none)
      grid(
        columns: (1fr, auto),
        align: (left + horizon, right + top),
        text(size: 9pt, fill: luma(90), weight: "medium", brand.at("name", default: "")),
        if icon != none { image("assets/" + icon, height: 22pt) } else { [] },
      )
      v(2pt)
      line(length: 100%, stroke: 0.4pt + luma(220))
    }
  },
  footer: context {
    set text(size: 8pt, fill: luma(120))
    grid(
      columns: (1fr, auto),
      payload.at("footer", default: ""),
      // Localized page count: the separator word arrives in the payload
      // ("1 of 3" / "1 von 3" / …); explicit current/total rather than a
      // numbering pattern, since pattern words could collide with numbering
      // symbols (e.g. Italian "di" contains roman-numeral "i").
      [#counter(page).display() #payload.at("page_of", default: "of") #counter(page).final().first()],
    )
  },
)
#set text(font: "Outfit", size: 10pt)

// A color of the document's theme, by role; a payload without a theme draws
// in the text color. Its fonts are left to Outfit, the one font bundled.
#let theme_colors = payload.at("theme", default: (:)).at("colors", default: (:))
#let theme_color(role) = rgb(theme_colors.at(role, default: "#000000"))

#let render_runs(runs) = {
  runs
    .map(r => {
      let t = r.at("text", default: "")
      // A "\n" run is a hard break (Lexical linebreak nodes); rendering it as
      // text would collapse to a space.
      if t == "\n" { return linebreak() }
      let body = if r.at("code", default: false) { raw(t) } else { [#t] }
      if r.at("bold", default: false) { body = strong(body) }
      if r.at("italic", default: false) { body = emph(body) }
      if r.at("strike", default: false) { body = strike(body) }
      if r.at("underline", default: false) { body = underline(body) }
      let url = r.at("link", default: none)
      if url != none { body = link(url, body) }
      body
    })
    .join()
}

#let render_list(lst, depth) = {
  // Items render one at a time so each item's nested lists appear directly
  // BENEATH it, not after all its siblings. Ordered lists keep their
  // numbering across the single-item enum() calls via start:. Tighten block
  // spacing so per-item calls read as one list.
  set block(above: 3pt, below: 3pt)
  let items = lst.at("items", default: ())
  let checklist = lst.at("checklist", default: false)
  let ordered = lst.at("ordered", default: false)
  let index = 1
  for item in items {
    let body = render_runs(item.at("runs", default: ()))
    pad(left: depth * 1em)[
      #if checklist [
        #box(if item.at("checked", default: false) [☑] else [☐]) #body
      ] else if ordered [
        #enum(start: index, body)
      ] else [
        #list(body)
      ]
    ]
    index += 1
    for nested in item.at("children", default: ()) {
      render_list(nested, depth + 1)
    }
  }
}

#let title = payload.at("title", default: "")
#if title != "" [
  #text(size: 18pt, weight: "bold", title)
  #let subtitle = payload.at("subtitle", default: "")
  #if subtitle != "" [
    #v(2pt)
    #text(size: 9pt, fill: luma(100), subtitle)
  ]
  #v(10pt)
]

// A table cell's border edge, by its line style (CSS px -> pt). Typst draws
// no double line, so a double one is drawn as heavy as the editor's.
#let border_stroke(edge) = {
  let style = edge.at("style", default: "thin")
  (
    paint: rgb(edge.at("color", default: "#000000")),
    thickness: if style == "medium" { 1.5pt } else if style in ("thick", "double") { 2.25pt } else { 0.75pt },
    dash: if style in ("dashed", "dotted") { style } else { none },
  )
}

// A table cell: its words in the cell's text defaults (a run's own format
// wins), on its fill, inside its borders, where its alignment puts them.
#let table_cell(runs, st, span) = {
  let body = [#render_runs(runs)]
  if st.at("underline", default: false) { body = underline(body) }
  if st.at("strike", default: false) { body = strike(body) }
  let font = (:)
  if st.at("bold", default: false) { font.insert("weight", "bold") }
  if st.at("italic", default: false) { font.insert("style", "italic") }
  if "color" in st { font.insert("fill", rgb(st.at("color"))) }
  if "fontSize" in st { font.insert("size", st.at("fontSize") * 0.75pt) }
  let stroke = (:)
  for (side, edge) in st.at("border", default: (:)) { stroke.insert(side, border_stroke(edge)) }
  let h = st.at("align", default: "left")
  let v = st.at("valign", default: "top")
  table.cell(
    colspan: span.at(0),
    rowspan: span.at(1),
    fill: if "fill" in st { rgb(st.at("fill")) } else { auto },
    stroke: stroke,
    align: (if h == "center" { center } else if h == "right" { right } else { left })
      + (if v == "middle" { horizon } else if v == "bottom" { bottom } else { top }),
    text(..font, body),
  )
}

// Callout colours, by kind: the panel's edge and its wash.
#let callout_colors = (
  info: rgb("#2563eb"),
  note: rgb("#64748b"),
  tip: rgb("#0d9488"),
  success: rgb("#16a34a"),
  warning: rgb("#d97706"),
  error: rgb("#dc2626"),
)

#let render_block(b) = {
  let btype = b.at("type", default: "paragraph")
  if btype == "heading" {
    let level = calc.min(b.at("level", default: 1), 4)
    let sizes = (14pt, 12.5pt, 11.5pt, 10.5pt)
    v(6pt)
    text(
      size: sizes.at(level - 1),
      weight: "bold",
      fill: if level <= 2 { theme_color("primary") } else { black },
      render_runs(b.at("runs", default: ())),
    )
    v(2pt)
  } else if btype == "title" {
    v(6pt)
    text(size: 22pt, fill: theme_color("primary"), render_runs(b.at("runs", default: ())))
    v(2pt)
  } else if btype == "subtitle" {
    par(text(size: 13pt, fill: theme_color("secondary"), render_runs(b.at("runs", default: ()))))
  } else if btype == "quote" {
    pad(
      left: 8pt,
      block(
        stroke: (left: 2pt + luma(180)),
        inset: (left: 8pt, y: 4pt),
        text(fill: luma(90), render_runs(b.at("runs", default: ()))),
      ),
    )
  } else if btype == "code" {
    block(
      fill: luma(246),
      inset: 8pt,
      radius: 3pt,
      width: 100%,
      raw(b.at("text", default: ""), lang: b.at("language", default: "")),
    )
  } else if btype == "pagebreak" {
    pagebreak(weak: true)
  } else if btype == "hr" {
    v(4pt)
    line(length: 100%, stroke: 0.5pt + luma(200))
    v(4pt)
  } else if btype == "list" {
    render_list(b, 0)
  } else if btype == "image" {
    let asset = b.at("asset", default: none)
    if asset != none {
      // Honor the editor's resize (CSS px -> pt at 0.75), clamped to the
      // content width (~470pt on A4 with these margins); untouched images
      // keep the 80% default.
      let wpx = b.at("width", default: none)
      let hpx = b.at("height", default: none)
      if wpx != none {
        image("assets/" + asset, width: calc.min(wpx * 0.75, 470) * 1pt)
      } else if hpx != none {
        image("assets/" + asset, height: calc.min(hpx * 0.75, 680) * 1pt)
      } else {
        image("assets/" + asset, width: 80%)
      }
    } else {
      let url = b.at("url", default: "")
      link(url)[#b.at("alt", default: url)]
    }
  } else if btype == "table" {
    let rows = b.at("rows", default: ())
    if rows.len() > 0 {
      let spans = b.at("spans", default: none)
      let styles = b.at("styles", default: none)
      let width = b.at("width", default: calc.max(..rows.map(r => r.len())))
      let cells = rows
        .enumerate()
        .map(((ri, r)) => {
          let line = r
            .enumerate()
            .map(((ci, c)) => table_cell(
              c,
              if styles == none { (:) } else { styles.at(ri).at(ci) },
              if spans == none { (1, 1) } else { spans.at(ri).at(ci) },
            ))
          // Merged cells are placed by the grid; a short plain row is filled out.
          if spans == none { line + ([],) * (width - r.len()) } else { line }
        })
      let head = b.at("header_rows", default: 0)
      // Resized columns keep their widths (CSS px -> pt), shared out over the
      // page instead where they add up to more than it holds (~470pt).
      let widths = b.at("col_widths", default: none)
      table(
        columns: if widths == none { width } else if widths.sum() * 0.75 <= 470 {
          widths.map(w => w * 0.75pt)
        } else { widths.map(w => w * 1fr) },
        inset: (x: 6pt, y: 5pt),
        stroke: 0.5pt + luma(210),
        ..(if head > 0 { (table.header(..cells.slice(0, head).flatten()),) } else { () }),
        ..cells.slice(head).flatten(),
      )
    }
  } else if btype == "drawing" {
    // A drawing's scene needs a browser to draw; a PDF leaves it out.
  } else if btype == "columns" {
    let columns = b.at("columns", default: ())
    if columns.len() > 0 {
      let widths = b.at("widths", default: ())
      grid(
        columns: columns.enumerate().map(((i, _)) => {
          let w = if i < widths.len() { widths.at(i) } else { 0 }
          if w > 0 { w * 1fr } else { 1fr }
        }),
        gutter: 12pt,
        ..columns.map(column => {
          for inner in column {
            render_block(inner)
          }
        }),
      )
    }
  } else if btype == "callout" {
    let color = callout_colors.at(b.at("variant", default: "note"), default: luma(120))
    block(
      width: 100%,
      fill: color.lighten(90%),
      stroke: (left: 3pt + color),
      inset: (left: 10pt, right: 8pt, y: 6pt),
      radius: 3pt,
      {
        text(weight: "bold", fill: color, upper(b.at("variant", default: "note").first()) + b.at("variant", default: "note").slice(1))
        for inner in b.at("blocks", default: ()) {
          render_block(inner)
        }
      },
    )
  } else {
    par(render_runs(b.at("runs", default: ())))
  }
}

#for b in blocks {
  render_block(b)
}
