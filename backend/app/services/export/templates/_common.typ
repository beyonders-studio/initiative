// What every export template shares: the page, with the community's brand
// band along its top and the footer's page count, a report's heading, and the
// blocks a document, a wiki page and a task's description print. Templates
// import it; it is never compiled as a template of its own (a template id
// cannot start with "_").

// Everything a template prints, as the export wrote it.
#let payload = json(bytes(sys.inputs.at("data", default: "{}")))

// The editor's CSS pixel on the printed page: its 16px text is 11pt, as its
// Page layout and a Word file have it. A document prints as Page layout shows
// it, so every size and space of its blocks below is the editor's own
// (`editor-theme.ts`, `editor-theme.css`): change them together.
#let px = 0.6875pt

// The editor's line under a rule and around a cell (`--border`), and what it
// fills behind code in a line (`--secondary`).
#let line_color = rgb("#e2e8f0")
#let wash = rgb("#f1f5f9")

// `body` in lines `height` tall, as CSS sets them: each run's words centered
// in its line, whatever its size, and nothing between two lines.
#let in_lines(height, body) = {
  set text(top-edge: height / 2 + 0.37em, bottom-edge: 0.37em - height / 2)
  set par(leading: 0pt)
  body
}

// The space over a paragraph and most blocks.
#let gap = 24 * px

// The bundled open fonts that draw the editor's fonts, with the same letter
// widths, or as near as an open font comes for Trebuchet MS and Verdana
// (fonts/README.md).
#let stand_ins = (
  "Arial": "Arimo",
  "Calibri": "Carlito",
  "Cambria": "Caladea",
  "Century Gothic": "TeX Gyre Adventor Unkerned",
  "Courier New": "Cousine",
  "Georgia": "Gelasio",
  "Times New Roman": "Tinos",
  "Trebuchet MS": "Fira Sans",
  "Verdana": "DejaVu Sans",
)

// The fonts that draw a font by name: its stand-in, a brand's uploaded font
// (staged beside these under its brand name), else Outfit, the app's own,
// for one the PDF doesn't have.
#let font_of(name) = (stand_ins.at(name, default: name), "Outfit")

// A paragraph's own spacing, where it sets any: `line`, a multiple of a
// single line, which is 1.2 times the text's size as Google Docs draws it,
// `before` and `after`, and its indents, `left` and `right`, in the editor's
// pixels.
#let spacing_of(b) = b.at("spacing", default: (:))

// The space a block keeps outside it: none on a side its paragraph sets,
// whose space is inside it instead, so it adds to the next block's, as in
// Word.
#let outside(b, above: auto, below: auto) = {
  let s = spacing_of(b)
  let args = (:)
  if "before" in s { args.insert("above", 0pt) } else if above != auto { args.insert("above", above) }
  if "after" in s { args.insert("below", 0pt) } else if below != auto { args.insert("below", below) }
  args
}

// A paragraph's space before and after it and its indents, as a pad.
#let pads(b) = {
  let s = spacing_of(b)
  (
    top: s.at("before", default: 0) * px,
    bottom: s.at("after", default: 0) * px,
    left: s.at("left", default: 0) * px,
    right: s.at("right", default: 0) * px,
  )
}

// A paragraph's own alignment across the page, or none where it sets none or
// justifies.
#let alignment_of(b) = (left: left, center: center, right: right).at(b.at("align", default: ""), default: none)

// How wide a block drawing a paragraph is: the width of the text where the
// paragraph sets its alignment, since a block is otherwise only as wide as
// its words, which leaves its lines nowhere to go.
#let width_of(b) = if "align" in b { 100% } else { auto }

// What a block holds, in its paragraph's line spacing and alignment and with
// its space before and after it and its indents, after the `markers` of the
// pictures and shapes behind or in front of the text that are in it.
// `line` is how tall its style's lines are.
#let inside(b, body, line: 28 * px) = {
  let s = spacing_of(b)
  let a = alignment_of(b)
  if b.at("align", default: none) == "justify" {
    body = {
      set par(justify: true)
      body
    }
  } else if a != none {
    body = {
      set align(a)
      body
    }
  }
  body = in_lines(if "line" in s { 1.2em * s.line } else { line }, body)
  let (top, bottom, left, right) = pads(b)
  let markers = b.at("markers", default: none)
  if left != 0pt or right != 0pt { body = pad(left: left, right: right, body) }
  if top == 0pt and bottom == 0pt { return markers + body }
  // Not in the pad, which would keep them clear on every page it goes on to.
  set par(spacing: 0pt)
  set block(spacing: 0pt)
  v(top)
  markers
  body
  v(bottom)
}

// The pictures and shapes behind the text (`front: false`) or in front of
// it on this page, each where its marker (`render_blocks`) was laid out,
// moved by its `x` and `y`, one with a higher `order` over the others. One
// reaching past the page is cut at its edge.
#let layers(front) = context {
  for marker in query(<layer>).sorted(key: marker => marker.value.order) {
    let at = marker.location()
    let layer = marker.value
    if at.page() == here().page() and layer.front == front {
      let (x, y) = at.position()
      place(top + left, dx: x + layer.x * px, dy: y + layer.y * px, layer.body)
    }
  }
}

// How wide and how tall the page's text runs; known only in `context`. A
// page whose four margins are equal reads them back as one length.
#let margin_at(side) = {
  let margin = if type(page.margin) == dictionary { page.margin.at(side) } else { page.margin }
  if type(margin) == relative { margin.length } else { margin }
}
#let text_width() = page.width - margin_at("left") - margin_at("right")
#let text_height() = page.height - margin_at("top") - margin_at("bottom")

// The page: its paper, in twips, and the margins the document sets, else
// `margin`; the export's metadata (who exported it, when, and its title) in
// the file; and on every page of a `report` the brand band and the footer. A
// margin too small for those grows to hold them, as in Word.
#let page_setup(payload, margin: (x: 1.8cm, y: 2cm), size: 10pt, report: true, body) = {
  let exported = payload.at("exported", default: (:))
  let own = payload.at("page", default: (:))
  let paper = own.at("pgSz", default: (w: 12240, h: 15840))
  let margins = own.at("pgMar", default: (:)).pairs().map(((side, n)) => (side, n * 0.05pt)).to-dict()
  let head = calc.max(margins.at("top", default: margin.y), if report { 36pt } else { 0pt })
  let foot = calc.max(margins.at("bottom", default: margin.y), if report { 24pt } else { 0pt })
  set document(
    title: payload.at("title", default: none),
    author: exported.at("by", default: ()),
    date: if "date" in exported { datetime(..exported.date) } else { auto },
  )
  set page(
    width: paper.w * 0.05pt,
    height: paper.h * 0.05pt,
    margin: (
      left: margins.at("left", default: margin.x),
      right: margins.at("right", default: margin.x),
      top: head,
      bottom: foot,
    ),
    // Closer to the text where a small margin leaves the band less room.
    header-ascent: calc.min(0.3 * head, head - 30pt),
    background: layers(false),
    foreground: layers(true),
    header: if report { context {
      // The page's band and footer are the app's, in its font, whatever font
      // the template sets its body in.
      set text(font: "Outfit")
      // Name on the left, icon top-right. Absent when no brand is supplied.
      let brand = payload.at("brand", default: none)
      if brand != none {
        let icon = brand.at("icon", default: none)
        set block(spacing: 4pt)
        grid(
          columns: (1fr, auto),
          align: (left + horizon, right + top),
          text(size: 9pt, fill: luma(90), weight: "medium", brand.at("name", default: "")),
          if icon != none { image("assets/" + icon, height: 22pt) } else { [] },
        )
        line(length: 100%, stroke: 0.4pt + luma(220))
      }
    } },
    footer: if report { context {
      set text(font: "Outfit", size: 8pt, fill: luma(120))
      grid(
        columns: (1fr, auto),
        payload.at("footer", default: ""),
        // Localized page count: the separator word arrives in the payload
        // ("1 of 3" / "1 von 3" / …); explicit current/total rather than a
        // numbering pattern, since pattern words could collide with numbering
        // symbols (e.g. Italian "di" contains roman-numeral "i").
        [#counter(page).display() #payload.at("page_of", default: "of") #counter(page).final().first()],
      )
    } },
  )
  set text(font: "Outfit", size: size)
  set text(hyphenate: true, lang: payload.at("lang", default: "en")) if "autoHyphenation" in own
  body
}

// A report's heading: its title, and the line under it saying what it holds.
#let report_heading(payload) = {
  text(size: 16pt, weight: "bold", payload.at("title", default: ""))
  let subtitle = payload.at("subtitle", default: "")
  if subtitle != "" {
    v(2pt)
    text(size: 9pt, fill: luma(100), subtitle)
  }
  v(6pt)
}

// A ticked or open box, drawn rather than set as a glyph, as the editor's is.
#let checkbox(checked, color: luma(60)) = block(
  width: 16 * px,
  height: 16 * px,
  radius: 4 * px,
  stroke: 1 * px + color,
  fill: if checked { color } else { none },
  if checked { align(center + horizon, text(size: 12 * px, weight: "bold", fill: white, "✓")) },
)

// A block no page ends inside, unless it is taller than a page.
#let whole(..args, body) = context {
  let drawn = block(..args, body)
  block(breakable: measure(drawn, width: text_width()).height > text_height(), ..args, body)
}

// A picture as the page formats it: its border, transparency and shadow are
// the SVG `frame` the export writes around it (`_picture_frame`), placed once
// the picture is laid out and its size known; it is turned and flipped
// inside its own box, which keeps its place.
#let picture(b, path, size, alt) = {
  let plain = image(path, ..size, alt: alt)
  let frame = b.at("frame", default: none)
  let drawn = if frame == none { plain } else {
    layout(region => {
      let laid = measure(plain, width: region.width)
      let (w, h) = (laid.width / px, laid.height / px)
      let (width, height) = (w + frame.inset + frame.right, h + frame.inset + frame.bottom)
      let svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='"
          + str(-frame.inset) + " " + str(-frame.inset) + " " + str(width) + " " + str(height)
          + "' width='" + str(width) + "' height='" + str(height) + "'>"
          + frame.svg.replace("{href}", path).replace("{w}", str(w)).replace("{h}", str(h))
          + "</svg>"
      )
      block(width: laid.width, height: laid.height, place(
        dx: -frame.inset * px,
        dy: -frame.inset * px,
        image(bytes(svg), format: "svg", width: width * px, height: height * px, alt: alt),
      ))
    })
  }
  let (turn, across, down) = (
    b.at("rotation", default: 0),
    b.at("flipHorizontal", default: false),
    b.at("flipVertical", default: false),
  )
  if turn == 0 and not across and not down {
    drawn
  } else {
    let flip(on) = if on { -100% } else { 100% }
    block(rotate(turn * 1deg, scale(x: flip(across), y: flip(down), drawn)))
  }
}

// A picture block, no wider than `room`: a widget's was taken at the width
// that prints its words the size the page's are when it fills the text's
// width; another keeps the editor's resize, and an untouched one is as wide
// as its pixels (`natural`, where the server could count them).
#let render_picture(b, room) = {
  let asset = b.at("asset", default: none)
  let alt = b.at("alt", default: none)
  if asset == none {
    let url = b.at("url", default: "")
    return link(url)[#b.at("alt", default: url)]
  }
  let wpx = b.at("width", default: none)
  let hpx = b.at("height", default: none)
  let size = if b.at("fill", default: false) {
    // A widget's fills the width. One taller than a page goes on over the
    // next, a page's height at a time, drawn at its own height in each part,
    // as one in a shorter block is squeezed to the block's.
    let path = "assets/" + asset
    let (tall, high) = (measure(image(path, width: room)).height, text_height())
    if tall > high {
      let whole = image(path, width: room, height: tall, alt: alt)
      return for k in range(calc.ceil(tall / high)) {
        block(
          width: room,
          height: calc.min(high, tall - k * high),
          clip: true,
          breakable: false,
          place(top, dy: -k * high, whole),
        )
      }
    }
    (width: 100%)
  } else if wpx != none and hpx != none {
    // Unlocked, both sides as they were given, shrunk alike to fit.
    let s = calc.min(1, room / (wpx * px), text_height() / (hpx * px))
    (width: wpx * px * s, height: hpx * px * s, fit: "stretch")
  } else if wpx != none {
    (width: calc.min(wpx * px, room))
  } else {
    let natural = b.at("natural", default: measure(image("assets/" + asset)).width / 1pt)
    (width: calc.min(natural * px, room))
  }
  picture(b, "assets/" + asset, size, alt)
}

// What a field says: its page's number, how many pages there are, the name of
// the file, or a date the export wrote.
#let field_text(r) = if r.field == "PAGE" {
  let first = payload.at("page", default: (:)).at("pgNumType", default: (start: 1)).start
  context str(first + here().page() - 1)
} else if r.field == "NUMPAGES" {
  context str(counter(page).final().first())
} else if r.field == "FILENAME" { payload.at("title", default: "") } else { r.text }

// Whether a paragraph or a list's item has a footnote. Typst moves a line to
// the next page with its footnote only where no block that parts holds it, so
// these are drawn out of one, or in one that doesn't part, where they can be.
#let noted(b) = b.at("runs", default: ()).any(r => "footnote" in r)

#let render_runs(runs) = {
  // A paragraph with no words, or one that ends in a line break, has an empty
  // line there.
  if runs.len() == 0 or runs.last().at("text", default: "") == "\n" { runs.push((text: sym.zws)) }
  runs
    .map(r => {
      // A picture in a table cell or a header, no wider than its line.
      if "picture" in r { return box(layout(region => render_picture(r.picture, region.width))) }
      // A footnote, which the document's template draws.
      if "footnote" in r { return [#metadata(r.footnote)<footnote>] }
      // A checklist item's box, in a table cell.
      // Placed, so its tick doesn't set its line.
      if "checked" in r {
        return box(width: 16 * px, height: 16 * px, baseline: 3 * px, place(checkbox(r.checked))) + h(8 * px)
      }
      let t = r.at("text", default: "")
      // A "\n" run is a hard break (Lexical linebreak nodes); rendering it as
      // text would collapse to a space.
      if t == "\n" { return linebreak() }
      let body = if "field" in r { field_text(r) } else if r.at("code", default: false) {
        // Typst sets raw text at 0.8 of the size around it.
        h(4 * px) + highlight(fill: wash, extent: 4 * px, radius: 6 * px, text(size: 1.25em, raw(t))) + h(4 * px)
      } else { [#t] }
      if r.at("bold", default: false) { body = strong(body) }
      if r.at("italic", default: false) { body = emph(body) }
      if r.at("strike", default: false) { body = strike(body) }
      if r.at("underline", default: false) { body = underline(body) }
      // Neither makes its line taller.
      let flat = text.with(top-edge: "baseline", bottom-edge: "baseline")
      if r.at("subscript", default: false) { body = sub(size: 0.75em, flat(body)) }
      if r.at("superscript", default: false) { body = super(size: 0.75em, flat(body)) }
      if "highlight" in r { body = highlight(fill: rgb(r.highlight), body) }
      if "fontSize" in r { body = text(size: r.fontSize * px, body) }
      if "font" in r { body = text(font: font_of(r.font), body) }
      let url = r.at("link", default: none)
      // A link is drawn in the editor's link color unless its words have one.
      let color = r.at("color", default: if url != none { "#2563eb" } else { none })
      if color != none { body = text(fill: rgb(color), body) }
      if url != none { body = link(url, body) }
      body
    })
    .join()
}

// How far apart a list's items sit, how tall their lines are, and how far in
// from each side of the list their words are.
#let item_spacing = 8 * px
#let item_line = 24 * px
#let item_inset = 32 * px
#let check_inset = 56 * px

// How a numbered list's level counts, by the editor's (CSS's) name for it.
#let number_patterns = (
  "decimal": "1.",
  "lower-alpha": "a.",
  "upper-alpha": "A.",
  "lower-roman": "i.",
  "upper-roman": "I.",
)

// A list, its nested lists inside the item they belong under. An ordered
// list numbers each depth the way the editor does, or the way the list chose,
// and a bulleted one has a disc, or the character or picture it chose;
// a checklist draws its boxes in a column of their own, so a line that wraps
// keeps under its words. An item's left indent moves its marker with its
// words, and not the lists inside it, as in Word: they are drawn `shift` back.
#let render_list(lst, depth: 0, color: luma(60), shift: 0pt) = {
  let left_of(item) = pads(item).left
  let checklist = lst.at("checklist", default: false)
  let item_body(item) = {
    let words = item
    if "left" in spacing_of(item) { let _ = words.spacing.remove("left") }
    let drawn = inside(words, line: item_line, render_runs(item.at("runs", default: ())))
    if checklist { whole(spacing: 0pt, drawn) } else { drawn }
    for nested in item.at("children", default: ()) {
      render_list(nested, depth: depth + 1, color: color, shift: -left_of(item))
    }
  }
  let items = lst.at("items", default: ())
  // None between items that set the space before them, as in the editor.
  let apart = if items.all(item => "before" in spacing_of(item)) { 0pt } else { item_spacing }
  // The width of the text where an item has its own alignment.
  let width = if items.any(item => "align" in item) { 100% } else { auto }
  // A marker ends 8px before its item's words.
  let marker(body) = box(width: item_inset - 8 * px, align(right, body))
  let draw(items, start) = if checklist {
    grid(
      columns: (check_inset, 1fr),
      row-gutter: apart,
      // A box sits beside its item's first line, past the item's space before.
      ..items
        .map(item => {
          let line = 1.2 * spacing_of(item).at("line", default: 1.25) * 16 * px
          (
            pad(
              left: item_inset,
              top: pads(item).top + 2 * px + (line - item_line) / 2,
              checkbox(item.at("checked", default: false), color: color),
            ),
            item_body(item),
          )
        })
        .flatten(),
    )
  } else if lst.at("ordered", default: false) {
    let pattern = number_patterns.at(
      lst.at("number_format", default: ""),
      default: ("1.", "I.", "i.", "A.", "a.").at(calc.rem(depth, 5)),
    )
    enum(
      numbering: n => marker(in_lines(item_line, numbering(pattern, n))),
      start: start,
      body-indent: 8 * px,
      spacing: apart,
      ..items.map(item_body),
    )
  } else {
    let bullet = lst.at("bullet", default: (:))
    list(
      marker: marker(in_lines(item_line, if "symbol" in bullet { bullet.symbol } else if "asset" in bullet {
        box(baseline: 3 * px, image("assets/" + bullet.asset, width: 16 * px, height: 16 * px, fit: "contain"))
      } else { h(1fr) + box(baseline: -3 * px, circle(radius: 2.75 * px, fill: black)) })),
      body-indent: 8 * px,
      spacing: apart,
      ..items.map(item_body),
    )
  }
  let alone(item) = depth == 0 and noted(item)
  // Items indented alike, one after another, are drawn as one list, in a pad
  // only where they are indented: a list in one can't part around a picture.
  let first = 0
  while first < items.len() {
    let left = left_of(items.at(first))
    let next = first + 1
    while (
      next < items.len()
        and left_of(items.at(next)) == left
        and not alone(items.at(next - 1))
        and not alone(items.at(next))
    ) { next += 1 }
    let drawn = draw(items.slice(first, next), first + lst.at("start", default: 1))
    let drawn = block.with(
      above: apart,
      below: if next < items.len() { apart } else { 0pt },
      width: width,
      inset: (right: if checklist { check_inset } else { item_inset }),
      if left + shift == 0pt { drawn } else { pad(left: left + shift, drawn) },
    )
    // Fewer lines than a page can end among.
    if alone(items.at(first)) {
      context drawn(breakable: measure(drawn(), width: text_width()).height >= 4 * item_line)
    } else { drawn() }
    first = next
  }
}

// A table cell's border edge, by its line style (CSS px -> pt), or none for a
// line taken off. Typst draws no double line, so a double one is drawn as
// heavy as the editor's.
#let border_stroke(edge) = {
  let style = edge.at("style", default: "thin")
  if style == "none" { none } else {(
    paint: rgb(edge.at("color", default: "#000000")),
    thickness: if style == "medium" { 1.5pt } else if style in ("thick", "double") { 2.25pt } else { 0.75pt },
    dash: if style in ("dashed", "dotted") { style } else { none },
  )}
}

// A table cell's words in the cell's text defaults (a run's own format wins).
// A cell whose paragraphs set their spacing or alignment has them in
// `paragraphs`, one each.
#let cell_words(runs, st, paragraphs: none) = {
  let body = {
    let pieces = ((),)
    for r in runs {
      if r.at("paragraph", default: false) { pieces.push(()) } else { pieces.at(-1).push(r) }
    }
    // Each placed where it is aligned, as wide as its words, so the column
    // is as wide as they need.
    let owns = if paragraphs == none { pieces.map(_ => (:)) } else { paragraphs }
    pieces.zip(owns).map(((piece, own)) => {
      let drawn = block(..outside(own, above: gap, below: 0pt), inside(own, line: 1.75em, render_runs(piece)))
      if alignment_of(own) == none { drawn } else { align(alignment_of(own), drawn) }
    }).join()
  }
  if st.at("underline", default: false) { body = underline(body) }
  if st.at("strike", default: false) { body = strike(body) }
  let font = (:)
  if st.at("bold", default: false) { font.insert("weight", "bold") }
  if st.at("italic", default: false) { font.insert("style", "italic") }
  if "color" in st { font.insert("fill", rgb(st.at("color"))) }
  if "fontSize" in st { font.insert("size", st.at("fontSize") * px) }
  if "fontFamily" in st { font.insert("font", font_of(st.at("fontFamily"))) }
  text(..font, body)
}

// A table cell: its words, on its fill, inside its borders, where its
// alignment puts them. `room` is how wide its column is: no page ends inside
// a row, unless one of its cells is taller than a page.
#let table_cell(runs, st, span, room, paragraphs: none) = {
  let body = cell_words(runs, st, paragraphs: paragraphs)
  let stroke = (:)
  for (side, edge) in st.at("border", default: (:)) { stroke.insert(side, border_stroke(edge)) }
  let h = st.at("align", default: "left")
  let v = st.at("valign", default: "top")
  table.cell(
    breakable: measure(body, width: room * span.at(0)).height + 17 * px > text_height(),
    colspan: span.at(0),
    rowspan: span.at(1),
    fill: if "fill" in st { rgb(st.at("fill")) } else { auto },
    stroke: stroke,
    align: (if h == "center" { center } else if h == "right" { right } else { left })
      + (if v == "middle" { horizon } else if v == "bottom" { bottom } else { top }),
    body,
  )
}

// Around a cell's words from side to side, its padding and half its lines.
#let cell_sides = 33 * px

// How wide the columns of a table fitted to its contents are, as a browser
// shares them out: each as wide as its longest line, or, where the page has
// less `room` than that, its widest letter and a share of the room left as
// large as what it is short of. What a merged cell needs past its columns is
// spread over them by their widths. `cells` have each cell's `runs`, `style`,
// `paragraphs`, `span` and the column it starts `at`.
#let fitted_columns(cells, count, room) = {
  let needs(words) = {
    let widths = (0pt,) * count
    for cell in cells.sorted(key: c => c.span) {
      let own = measure(cell_words(words(cell.runs), cell.style, paragraphs: cell.paragraphs)).width + cell_sides
      let over = range(cell.at, calc.min(cell.at + cell.span, count))
      let have = over.map(i => widths.at(i)).sum()
      if own <= have { continue }
      for i in over {
        let share = if have == 0pt { 1 / over.len() } else { widths.at(i) / have }
        widths.at(i) += (own - have) * share
      }
    }
    widths
  }
  let most = needs(runs => runs)
  if most.sum() <= room { return most }
  let letters(run) = if "text" in run { (..run, text: run.text.clusters().join("\n", default: "")) } else { run }
  let least = needs(runs => runs.map(letters))
  let share = calc.max(0, (room - least.sum()) / (most.sum() - least.sum()))
  least.zip(most).map(((a, b)) => a + (b - a) * share)
}

// The icons of the editor's callouts (lucide), by kind.
#let callout_icons = (
  "info": "<circle cx='12' cy='12' r='10'/><path d='M12 16v-4'/><path d='M12 8h.01'/>",
  "note": "<path d='M21.174 6.812a1 1 0 0 0-3.986-3.987L3.842 16.174a2 2 0 0 0-.5.83l-1.321 4.352a.5.5 0 0 0 .623.622l4.353-1.32a2 2 0 0 0 .83-.497z'/><path d='m15 5 4 4'/>",
  "tip": "<path d='M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5'/><path d='M9 18h6'/><path d='M10 22h4'/>",
  "success": "<circle cx='12' cy='12' r='10'/><path d='m9 12 2 2 4-4'/>",
  "warning": "<path d='m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3'/><path d='M12 9v4'/><path d='M12 17h.01'/>",
  "error": "<path d='m15 9-6 6'/><path d='M2.586 16.726A2 2 0 0 1 2 15.312V8.688a2 2 0 0 1 .586-1.414l4.688-4.688A2 2 0 0 1 8.688 2h6.624a2 2 0 0 1 1.414.586l4.688 4.688A2 2 0 0 1 22 8.688v6.624a2 2 0 0 1-.586 1.414l-4.688 4.688a2 2 0 0 1-1.414.586H8.688a2 2 0 0 1-1.414-.586z'/><path d='m9 9 6 6'/>",
)

// One block of a document. `theme` is the document's: its title, subtitle
// and first two heading levels are drawn in its colors, and its title and
// headings in its heading font (its body font is the page's, set by the
// template). `offset` moves its headings below the page's own, as a task's
// description sits under its task.
#let render_block(b, theme: (:), offset: 0) = {
  let colors = theme.at("colors", default: (:))
  let theme_color(role) = rgb(colors.at(role, default: "#000000"))
  let heading_font = theme.at("fonts", default: (:)).at("heading", default: none)
  let in_heading_font(body) = if heading_font == none { body } else { text(font: font_of(heading_font), body) }
  let btype = b.at("type", default: "paragraph")
  if btype == "heading" {
    let level = calc.min(b.at("level", default: 1) + offset, 6)
    // Real headings, so the PDF has bookmarks and a reader can move by them.
    // A second-level heading keeps the rule the editor draws under it.
    let (size, line) = ((48, 48), (30, 36), (24, 32), (20, 28), (18, 28), (16, 24)).at(level - 1)
    show heading: it => {
      set text(
        size: size * px,
        weight: if level == 1 { 800 } else { 600 },
        tracking: -0.025em,
        fill: if level <= 2 { theme_color("primary") } else { black },
      )
      block(
        ..outside(b, above: b.at("above", default: gap), below: 0pt),
        width: 100%,
        sticky: true,
        breakable: not noted(b),
        stroke: if level == 2 { (bottom: 1 * px + line_color) } else { none },
        // Its own space over its line, or the space after it.
        inset: if level == 2 { (bottom: if "after" in spacing_of(b) { 1 * px } else { 9 * px }) } else { 0pt },
        inside(b, line: line * px, in_heading_font(it.body)),
      )
    }
    heading(level: level, render_runs(b.at("runs", default: ())))
  } else if btype == "title" {
    set text(size: 60 * px, weight: 700, tracking: -0.025em, fill: theme_color("primary"))
    block(
      ..outside(b, above: gap, below: 0pt),
      width: width_of(b),
      inside(b, line: 60 * px, in_heading_font(render_runs(b.at("runs", default: ())))),
    )
  } else if btype == "subtitle" {
    set text(size: 20 * px, fill: theme_color("secondary"))
    block(
      ..outside(b, above: 8 * px, below: 0pt),
      width: width_of(b),
      inside(b, line: 32 * px, render_runs(b.at("runs", default: ()))),
    )
  } else if btype == "quote" {
    whole(
      ..outside(b, above: gap, below: 0pt),
      stroke: (left: 2 * px + line_color),
      inset: (left: 26 * px),
      width: width_of(b),
      inside(b, line: 24 * px, text(style: "italic", render_runs(b.at("runs", default: ())))),
    )
  } else if btype == "code" {
    // Its lines numbered down its side, past a rule.
    let code = b.at("text", default: "")
    let numbers = 7.8 * px * str(code.split("\n").len()).len()
    show raw.line: it => {
      let number = str(it.number)
      h(numbers - 44 * px - 7.8 * px * number.len())
      text(fill: luma(119), number)
      h(44 * px - numbers)
      it.body
    }
    whole(
      above: 8 * px,
      below: 8 * px,
      stroke: 1 * px + luma(204),
      inset: 1 * px,
      radius: 8 * px,
      width: 100%,
      grid(
        columns: (numbers + 16 * px, 1fr),
        grid.vline(x: 1, stroke: 1 * px + luma(204)),
        [],
        pad(left: 52 * px - 16 * px - numbers, rest: 8 * px, in_lines(1.53 * 13 * px, text(
          size: 1.25 * 13 * px,
          raw(code, lang: b.at("language", default: ""), block: true),
        ))),
      ),
    )
  } else if btype == "pagebreak" {
    pagebreak(weak: true)
  } else if btype == "hr" {
    block(above: 12 * px, below: 12 * px, inset: (y: 2 * px), line(length: 100%, stroke: 2 * px + wash))
  } else if btype == "list" {
    render_list(b, color: theme_color("primary"))
  } else if btype == "image" {
    // It stands on its line, whose words would reach 8px below it.
    context {
      let drawn = render_picture(b, text_width())
      if "caption" in b {
        // Its words go no wider than it is.
        drawn = block(width: measure(drawn, width: text_width()).width, {
          block(spacing: 0pt, drawn)
          block(above: 4 * px, below: 0pt, in_lines(28 * px, emph(b.caption)))
        })
      }
      block(above: gap, below: 0pt, inset: (bottom: if "wrap" in b { 0pt } else { 8 * px }), drawn)
    }
  } else if btype == "table" {
    let rows = b.at("rows", default: ())
    if rows.len() > 0 {
      let spans = b.at("spans", default: none)
      let styles = b.at("styles", default: none)
      let cell_paragraphs = b.at("cell_paragraphs", default: none)
      let width = b.at("width", default: calc.max(..rows.map(r => r.len())))
      let head = b.at("header_rows", default: 0)
      // Columns share the page evenly, as the editor draws them, until they
      // are resized. Resized, they keep their widths, shared out over the page
      // instead where they add up to more than it holds, or where the table
      // is fitted to it; fitted to its contents, a column is as wide as what
      // it holds.
      let widths = b.at("col_widths", default: none)
      let fit = b.at("auto_fit", default: none)
      let style_at(ri, ci) = if styles == none { (:) } else { styles.at(ri).at(ci) }
      let span_at(ri, ci) = if spans == none { (1, 1) } else { spans.at(ri).at(ci) }
      let own_at(ri, ci) = if cell_paragraphs == none { none } else { cell_paragraphs.at(ri).at(ci) }
      context {
        let columns = if fit == "contents" {
          // The columns a cell above reaches down into are taken.
          let free = (0,) * width
          let cells = ()
          for (ri, r) in rows.enumerate() {
            let at = 0
            for (ci, runs) in r.enumerate() {
              while at < width and free.at(at) > ri { at += 1 }
              if at == width { break }
              let (across, down) = span_at(ri, ci)
              cells.push((runs: runs, style: style_at(ri, ci), paragraphs: own_at(ri, ci), span: across, at: at))
              for i in range(at, calc.min(at + across, width)) { free.at(i) = ri + down }
              at = calc.min(at + across, width)
            }
          }
          fitted_columns(cells, width, text_width())
        } else if widths == none { (1fr,) * width } else if (
          fit != "window" and widths.sum() * px <= text_width()
        ) { widths.map(w => w * px) } else { widths.map(w => w * 1fr) }
        let room = text_width() / width - cell_sides
        let cells = rows
          .enumerate()
          .map(((ri, r)) => {
            let line = r
              .enumerate()
              .map(((ci, c)) => table_cell(
                c,
                style_at(ri, ci),
                span_at(ri, ci),
                room,
                paragraphs: own_at(ri, ci),
              ))
            // Merged cells are placed by the grid; a short plain row is filled out.
            if spans == none { line + ([],) * (width - r.len()) } else { line }
          })
        block(spacing: 0pt, table(
          columns: columns,
          // Around the words, the cell's padding and half its line.
          inset: (x: 16.5 * px, y: 8.5 * px),
          stroke: 1 * px + line_color,
          // Repeated on each page the table runs onto.
          ..(if head > 0 { (table.header(..cells.slice(0, head).flatten()),) } else { () }),
          ..cells.slice(head).flatten(),
        ))
      }
    }
  } else if btype == "shape" {
    // Drawn as the page draws it, its words centered in its text box at the
    // page's 14px; a line, an arc or a bracket holds none, and with no words
    // its alt text names it. Turned inside its box, which keeps its place.
    // One the server's editor could not draw is its words alone.
    let held = b.at("blocks", default: ())
    let words = {
      set text(size: 14 * px, weight: "regular")
      set text(fill: rgb(b.ink)) if b.at("ink", default: none) != none
      for inner in held {
        if inner.type == "paragraph" {
          block(spacing: 0pt, width: width_of(inner), inside(inner, line: 20 * px, render_runs(inner.runs)))
        } else { render_block(inner, theme: theme, offset: offset) }
      }
    }
    if "svg" in b {
      let (svg, area) = (b.svg, b.text)
      let alt = if held.len() == 0 and b.alt != "" { b.alt } else { none }
      block(above: gap, below: 0pt, rotate(b.rotation * 1deg, block(width: b.width * px, height: b.height * px, {
        place(
          dx: svg.left * px,
          dy: svg.top * px,
          // Both sides, or the image is cropped to the shape's box.
          image(
            bytes(svg.data),
            format: "svg",
            width: svg.width * px,
            height: svg.height * px,
            alt: alt,
          ),
        )
        if not b.open {
          place(
            dx: area.left * px,
            dy: area.top * px,
            box(
              width: (area.right - area.left) * px,
              height: (area.bottom - area.top) * px,
              inset: 4 * px,
              clip: true,
              align(center + horizon, words),
            ),
          )
        }
      })))
    } else {
      words
    }
  } else if btype == "drawing" {
    // A drawing's scene needs a browser to draw; a PDF leaves it out.
  } else if btype == "columns" {
    let columns = b.at("columns", default: ())
    if columns.len() > 0 {
      let widths = b.at("widths", default: ())
      whole(spacing: 10 * px, grid(
        columns: columns.enumerate().map(((i, _)) => {
          let w = if i < widths.len() { widths.at(i) } else { 0 }
          if w > 0 { w * 1fr } else { 1fr }
        }),
        gutter: 10 * px,
        inset: (x: 17 * px, y: 9 * px),
        ..columns.map(column => {
          for inner in column {
            render_block(inner, theme: theme, offset: offset)
          }
        }),
      ))
    }
  } else if btype == "callout" {
    // The editor's panel: its kind's colour around it and washed through it.
    let color = rgb(b.at("color", default: "#64748b"))
    let icon = callout_icons.at(b.at("variant", default: "note"), default: callout_icons.note)
    whole(
      above: gap,
      below: 0pt,
      width: 100%,
      fill: color.lighten(90%),
      stroke: 1 * px + color.lighten(65%),
      inset: (left: 45 * px, right: 41 * px, y: 13 * px),
      radius: 8 * px,
      {
        place(dx: -29.6 * px, dy: 4 * px, image(
          bytes(
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='"
              + color.to-hex()
              + "' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'>"
              + icon
              + "</svg>",
          ),
          format: "svg",
          width: 18 * px,
        ))
        for inner in b.at("blocks", default: ()) {
          render_block(inner, theme: theme, offset: offset)
        }
      },
    )
  } else {
    let words = par(render_runs(b.at("runs", default: ())))
    let (left, right) = pads(b)
    let above = outside(b, above: b.at("above", default: gap), below: 0pt)
    if noted(b) and right == 0pt and (left == 0pt or b.at("align", default: "") not in ("center", "right")) {
      // Its space and its indent, without a pad.
      if "before" not in spacing_of(b) and "above" not in b { v(gap, weak: true) }
      set par(spacing: 0pt, first-line-indent: (amount: left, all: true), hanging-indent: left)
      inside((..b, spacing: (..spacing_of(b), left: 0)), words)
    } else {
      block(..above, width: width_of(b), inside(b, words))
    }
  }
}

// A picture or a shape at the left or right edge, at the top of the text, its
// distances from the text beside it and below it, and `held`, the blocks it holds,
// flowing beside it and on below it, as the page wraps them. Laid out by the
// package meander, kept under packages/; never hyphenated, which would make
// meander load another package to break the words.
#let wrap_around(b, held, theme: (:), offset: 0) = {
  import "@preview/meander:0.4.6"
  let object = pad(top: b.wrap.distT * px, render_block(b, theme: theme, offset: offset))
  let beyond = b.wrap.distB * px
  let side = if b.wrap.mode == "left" { left } else { right }
  let between = (if side == left { b.wrap.distR } else { b.wrap.distL }) * px
  let beside = if side == left { (right: between) } else { (left: between) }
  v(gap, weak: true)
  layout(region => {
    let (width, height: tall) = measure(object, width: region.width)
    let height = tall
    // A line that starts beside it stays beside it, so words that run on
    // below it do from the end of a line.
    let line = 28 * px
    let words = held.map(inner => render_block(inner, theme: theme, offset: offset)).join()
    if measure(words, width: region.width - width - between).height > height + beyond {
      height = calc.ceil((height + beyond) / line) * line - beyond
    }
    // Room for it and the space under it, on the next page where this one has
    // too little left; it starts at the top of that room.
    block(width: 100%, height: height + beyond, breakable: false, above: gap, below: 0pt)
    v(-(height + beyond))
    meander.reflow({
      import meander: container, content, contour, opt, placed
      // What goes on below starts at the space under it, as on the page.
      opt.placement.spacing(above: 0pt, below: 0pt)
      placed(top + side, boundary: contour.margin(..beside, bottom: height + beyond - tall), object)
      container(height: height + beyond)
      content(hyphenate: false, {
        set par(spacing: gap)
        for inner in held {
          let drawn = render_block(inner, theme: theme, offset: offset)
          // Out of its block, which meander cannot part, so a paragraph or
          // a list goes on below from the line it reached. One with its own
          // space or indents it cannot part either way, and needs the space
          // around a paragraph said.
          if drawn.func() != block { drawn } else if drawn.body.func() != pad { drawn.body } else {
            block(above: gap, below: 0pt, drawn.body)
          }
        }
      })
    })
  })
}

// A picture or a shape on a line of its own, `x` from the column's left edge,
// with its distances from the text over and under it.
#let on_its_line(b, theme: (:), offset: 0) = block(
  ..outside(b, above: gap, below: 0pt),
  width: 100%,
  breakable: false,
  layout(region => {
    let object = render_block(b, theme: theme, offset: offset)
    let spare = calc.max(0pt, region.width - measure(object, width: region.width).width)
    pad(left: calc.min(b.wrap.x * px, spare), top: pads(b).top + b.wrap.distT * px, bottom: pads(b).bottom + b.wrap.distB * px, object)
  }),
)

// A footnote's words, under its `number`, which their first line starts with.
#let render_note(number, blocks, theme: (:)) = {
  set text(size: 14 * px, weight: "regular", style: "normal", fill: black, tracking: 0pt)
  let number = super(size: 0.75em, text(top-edge: "baseline", bottom-edge: "baseline", number)) + h(4 * px)
  if blocks.len() == 0 or blocks.first().type != "paragraph" { blocks.insert(0, (type: "paragraph", runs: ())) }
  for (i, b) in blocks.enumerate() {
    if b.type == "paragraph" {
      let words = if i == 0 { number } + render_runs(b.runs)
      block(spacing: 0pt, width: width_of(b), inside(b, line: 20 * px, par(words)))
    } else { render_block(b, theme: theme) }
  }
}

// A paragraph or a heading with footnotes. Typst looks for room for a footnote
// with its line alone, so one whose line then goes to the next page, with the
// lines or the block it is kept with, would stay behind. The footnotes in the
// least of it that can end a page are put in a block as tall as that, which
// goes to the next page with them, and it is drawn over that block. The least
// of a paragraph is two lines, or all of fewer than four; of a heading, itself
// and the least of the `next` block.
#let held(b, next, theme: (:), offset: 0) = context {
  let draw = render_block.with(theme: theme, offset: offset)
  let tall(b) = measure(draw(b), width: text_width()).height
  let least(b) = {
    let height = tall(b)
    if b.type != "paragraph" { return height }
    let (top, bottom) = pads(b)
    let s = spacing_of(b)
    let line = if "line" in s { 1.2 * s.line * 16 * px } else { 28 * px }
    let words = height - top - bottom
    top + if words >= 4 * line { 2 * line } else { words }
  }
  let height = least(b)
  let after = if b.type == "paragraph" { pads(b).bottom } else { 0pt }
  let number = counter(footnote).get().first()
  let notes = ()
  let runs = b.runs
  for (i, r) in runs.enumerate() {
    if "footnote" in r and tall((..b, runs: b.runs.slice(0, i + 1))) - after <= height {
      notes.push(r)
      runs.at(i) = (text: str(number + notes.len()), superscript: true)
    }
  }
  // A space before it goes to the next page with its first lines too.
  if notes.len() == 0 and pads(b).top == 0pt { return draw(b) }
  if b.type == "heading" and next != none { height = calc.min(height + outside(next, above: gap).above + least(next), text_height()) }
  block(height: height, breakable: false, above: outside(b, above: gap).above, below: 0pt, hide(render_runs(notes)))
  v(-height)
  draw((..b, runs: runs, above: 0pt))
}

// A document's blocks. A picture or a shape at an edge holds the `count`
// blocks after it; one behind or in front of the text is a marker the page
// draws it at (`layers`), taking no room, in the paragraph or heading it is in.
#let render_blocks(blocks, theme: (:), offset: 0) = {
  set text(size: 16 * px)
  let i = 0
  let markers = none
  while i < blocks.len() {
    let b = blocks.at(i)
    let wrap = b.at("wrap", default: none)
    let count = 0
    // The first block of a document keeps its space over it, but for a
    // paragraph's or a heading's.
    if i == 0 and wrap == none { v((quote: gap, callout: gap, list: item_spacing, code: 8 * px).at(b.type, default: 0pt)) }
    // Nor has a table any space of its own, but between it and another.
    if i > 0 and b.type == "table" and blocks.at(i - 1).type == "table" { v(gap, weak: true) }
    if wrap == none {
      if b.type in ("paragraph", "heading") { b.insert("markers", markers) } else { markers }
      markers = none
      if (noted(b) or pads(b).top > 0pt) and b.type in ("paragraph", "heading") {
        held(b, blocks.at(i + 1, default: none), theme: theme, offset: offset)
      } else {
        render_block(b, theme: theme, offset: offset)
      }
    } else if wrap.mode == "left" or wrap.mode == "right" {
      markers
      markers = none
      count = calc.min(b.at("count", default: 0), blocks.len() - i - 1)
      wrap_around(b, blocks.slice(i + 1, i + 1 + count), theme: theme, offset: offset)
    } else if wrap.mode == "topAndBottom" {
      markers
      markers = none
      on_its_line(b, theme: theme, offset: offset)
    } else {
      let body = render_block(b, theme: theme, offset: offset)
      markers += [#metadata((front: wrap.mode == "front", x: wrap.x, y: wrap.y, order: wrap.at("order", default: 0), body: body)) <layer>]
    }
    i += 1 + count
  }
  markers
}

// A table of rows under a header row that repeats on every page.
#let data_table(cols, rows) = {
  // Width hints are a closed vocabulary (payload-controlled, so no arbitrary
  // track expressions); unknown values fall back to auto.
  let track(w) = if w == "2fr" { 2fr } else if w == "1fr" { 1fr } else { auto }
  // Cells can be numbers (counter values, rotation order) — render as text.
  let cell(v) = if v == none { "" } else { str(v) }
  table(
    columns: cols.map(c => track(c.at("width", default: "auto"))),
    inset: (x: 6pt, y: 5pt),
    stroke: none,
    fill: (_, y) => if y == 0 { luma(230) } else if calc.odd(y) { luma(247) } else { white },
    table.header(..cols.map(c => strong(cell(c.at("label", default: ""))))),
    ..rows
      .map(r => cols.map(c => cell(r.at(c.at("key", default: ""), default: ""))))
      .flatten()
  )
}
