// What every export template shares: the page, with the community's brand
// band along its top and the footer's page count, a report's heading, and the
// blocks a document, a wiki page and a task's description print. Templates
// import it; it is never compiled as a template of its own (a template id
// cannot start with "_").

// The editor's CSS pixel on the printed page: its 16px text prints at the
// 10pt the page's text is set in, and whatever it sizes in pixels (a picture,
// a column, a cell's font) keeps its size beside that text.
#let px = 0.625pt

// The bundled open fonts that draw the editor's fonts, with the same letter
// widths, or as near as an open font comes for Trebuchet MS and Verdana
// (fonts/README.md).
#let stand_ins = (
  "Arial": "Arimo",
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
// its space before and after it and its indents.
#let inside(b, body) = {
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
  if "line" in s {
    // Baseline to baseline whatever the font: a line's edges are one em
    // apart, and the leading is the rest.
    body = {
      set text(top-edge: 0.8em, bottom-edge: -0.2em)
      set par(leading: (1.2 * s.line - 1) * 1em)
      body
    }
  }
  if ("before", "after", "left", "right").any(side => side in s) { body = pad(..pads(b), body) }
  body
}

// The pictures and shapes behind the text (`front: false`) or in front of
// it on this page, each where its marker (`render_blocks`) was laid out,
// moved by its `x` and `y`. One reaching past the page is cut at its edge.
#let layers(front) = context {
  for marker in query(<layer>) {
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
#let margin_at(side) = if type(page.margin) == dictionary { page.margin.at(side) } else { page.margin }
#let text_width() = page.width - margin_at("left") - margin_at("right")
#let text_height() = page.height - margin_at("top") - margin_at("bottom")

// The page: its paper, in twips, and the margins the document sets, else
// `margin`; the brand band and the footer on every page; the export's
// metadata (who exported it, when, and its title) in the file. A margin too
// small for the band or the footer grows to hold it, as in Word.
#let page_setup(payload, margin: (x: 1.8cm, y: 2cm), size: 10pt, body) = {
  let exported = payload.at("exported", default: (:))
  let own = payload.at("page", default: (:))
  let paper = own.at("pgSz", default: (w: 12240, h: 15840))
  let margins = own.at("pgMar", default: (:)).pairs().map(((side, n)) => (side, n * 0.05pt)).to-dict()
  let head = calc.max(margins.at("top", default: margin.y), 36pt)
  let foot = calc.max(margins.at("bottom", default: margin.y), 24pt)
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
    header: context {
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
    },
    footer: context {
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
    },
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

// A ticked or open box, drawn rather than set as a glyph, so it is the size
// of the words beside it, as the editor's is.
#let checkbox(checked, color: luma(60)) = box(
  width: 0.85em,
  height: 0.85em,
  radius: 0.18em,
  baseline: 0.12em,
  stroke: 0.07em + (if checked { color } else { luma(130) }),
  fill: if checked { color } else { none },
  if checked { align(center + horizon, text(size: 0.7em, weight: "bold", fill: white, "✓")) },
)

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
// width; another keeps the editor's resize, and an untouched one 80%.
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
    (width: 80%)
  }
  picture(b, "assets/" + asset, size, alt)
}

#let render_runs(runs) = {
  runs
    .map(r => {
      // A picture in a table cell, as wide as the cell holds at most.
      if "picture" in r { return layout(region => render_picture(r.picture, region.width)) }
      let t = r.at("text", default: "")
      // A "\n" run is a hard break (Lexical linebreak nodes); rendering it as
      // text would collapse to a space.
      if t == "\n" { return linebreak() }
      let body = if r.at("code", default: false) { raw(t) } else { [#t] }
      if r.at("bold", default: false) { body = strong(body) }
      if r.at("italic", default: false) { body = emph(body) }
      if r.at("strike", default: false) { body = strike(body) }
      if r.at("underline", default: false) { body = underline(body) }
      if r.at("subscript", default: false) { body = sub(body) }
      if r.at("superscript", default: false) { body = super(body) }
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

// How far apart a list's items sit: a little further than a paragraph's
// lines, as in the editor.
#let item_spacing = 0.85em

// How a numbered list's level counts, by the editor's (CSS's) name for it.
#let number_patterns = (
  "decimal": "1.",
  "lower-alpha": "a.",
  "upper-alpha": "A.",
  "lower-roman": "i.",
  "upper-roman": "I.",
)

// A list, its nested lists inside the item they belong under. An ordered
// list numbers each depth the way the editor does, or the way the list chose;
// a checklist draws its boxes in a column of their own, so a line that wraps
// keeps under its words. An item's left indent moves its marker with its
// words, and not the lists inside it, as in Word: they are drawn `shift` back.
#let render_list(lst, depth: 0, color: luma(60), shift: 0pt) = {
  let left_of(item) = pads(item).left
  let item_body(item) = {
    let words = item
    if "left" in spacing_of(item) { let _ = words.spacing.remove("left") }
    inside(words, render_runs(item.at("runs", default: ())))
    for nested in item.at("children", default: ()) {
      render_list(nested, depth: depth + 1, color: color, shift: -left_of(item))
    }
  }
  let items = lst.at("items", default: ())
  // Close under the line that leads into it, a paragraph's space after it;
  // the width of the text where an item has its own alignment.
  let width = if items.any(item => "align" in item) { 100% } else { auto }
  let draw(items, start) = if lst.at("checklist", default: false) {
    grid(
      columns: (auto, 1fr),
      column-gutter: 0.45em,
      row-gutter: item_spacing,
      // A box sits beside its item's first line, past the item's space before.
      ..items
        .map(item => (
          pad(top: pads(item).top, checkbox(item.at("checked", default: false), color: color)),
          item_body(item),
        ))
        .flatten(),
    )
  } else if lst.at("ordered", default: false) {
    enum(
      numbering: number_patterns.at(
        lst.at("number_format", default: ""),
        default: ("1.", "I.", "i.", "A.", "a.").at(calc.rem(depth, 5)),
      ),
      start: start,
      spacing: item_spacing,
      ..items.map(item_body),
    )
  } else {
    list(marker: [•], spacing: item_spacing, ..items.map(item_body))
  }
  // Items indented alike, one after another, are drawn as one list, in a pad
  // only where they are indented: a list in one can't part around a picture.
  let first = 0
  while first < items.len() {
    let left = left_of(items.at(first))
    let next = first + 1
    while next < items.len() and left_of(items.at(next)) == left { next += 1 }
    let drawn = draw(items.slice(first, next), first + lst.at("start", default: 1))
    block(
      above: item_spacing,
      below: if next < items.len() { item_spacing } else { auto },
      width: width,
      if left + shift == 0pt { drawn } else { pad(left: left + shift, drawn) },
    )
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

// A table cell: its words in the cell's text defaults (a run's own format
// wins), on its fill, inside its borders, where its alignment puts them. A
// cell whose paragraphs set their spacing or alignment (`paragraphs`, one
// each) has them apart, each in its own; otherwise they stand a line apart.
#let table_cell(runs, st, span, paragraphs: none) = {
  let body = if paragraphs == none { [#render_runs(runs)] } else {
    let pieces = ((),)
    for r in runs {
      if r.at("paragraph", default: false) { pieces.push(()) } else { pieces.at(-1).push(r) }
    }
    // Each placed where it is aligned, as wide as its words, so the column
    // is as wide as they need.
    pieces.zip(paragraphs).map(((piece, own)) => {
      let drawn = block(spacing: 0pt, inside(own, render_runs(piece)))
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
    // The editor's scale, set for paper; a second-level heading keeps the
    // rule the editor draws under it.
    show heading: it => {
      set text(
        size: (18pt, 15pt, 13pt, 11.5pt, 10.5pt, 10pt).at(level - 1),
        weight: "bold",
        fill: if level <= 2 { theme_color("primary") } else { black },
      )
      block(
        ..outside(b, above: 1.6em, below: 0.8em),
        width: 100%,
        stroke: if level == 2 { (bottom: 0.5pt + luma(215)) } else { none },
        inset: if level == 2 { (bottom: 4pt) } else { 0pt },
        inside(b, in_heading_font(it.body)),
      )
    }
    heading(level: level, render_runs(b.at("runs", default: ())))
  } else if btype == "title" {
    block(
      ..outside(b, above: 12pt, below: 8pt),
      width: width_of(b),
      inside(b, in_heading_font(text(size: 24pt, fill: theme_color("primary"), render_runs(b.at("runs", default: ()))))),
    )
  } else if btype == "subtitle" {
    block(
      ..outside(b, below: 16pt),
      width: width_of(b),
      inside(b, text(size: 13pt, fill: theme_color("secondary"), render_runs(b.at("runs", default: ())))),
    )
  } else if btype == "quote" {
    block(
      ..outside(b),
      pad(
        left: 8pt,
        block(
          stroke: (left: 2pt + luma(180)),
          inset: (left: 8pt, y: 4pt),
          width: width_of(b),
          inside(b, text(fill: luma(90), style: "italic", render_runs(b.at("runs", default: ())))),
        ),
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
    block(above: 1em, below: 1em, line(length: 100%, stroke: 0.5pt + luma(200)))
  } else if btype == "list" {
    render_list(b, color: theme_color("primary"))
  } else if btype == "image" {
    context render_picture(b, text_width())
  } else if btype == "table" {
    let rows = b.at("rows", default: ())
    if rows.len() > 0 {
      let spans = b.at("spans", default: none)
      let styles = b.at("styles", default: none)
      let cell_paragraphs = b.at("cell_paragraphs", default: none)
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
              paragraphs: if cell_paragraphs == none { none } else { cell_paragraphs.at(ri).at(ci) },
            ))
          // Merged cells are placed by the grid; a short plain row is filled out.
          if spans == none { line + ([],) * (width - r.len()) } else { line }
        })
      let head = b.at("header_rows", default: 0)
      // Columns share the page evenly, as the editor draws them, until they
      // are resized. Resized, they keep their widths, shared out over the page
      // instead where they add up to more than it holds, or where the table
      // is fitted to it; fitted to its contents, a column is as wide as what
      // it holds.
      let widths = b.at("col_widths", default: none)
      let fit = b.at("auto_fit", default: none)
      context table(
        columns: if fit == "contents" { (auto,) * width } else if widths == none { (1fr,) * width } else if (
          fit != "window" and widths.sum() * px <= text_width()
        ) { widths.map(w => w * px) } else { widths.map(w => w * 1fr) },
        inset: (x: 6pt, y: 5pt),
        stroke: 0.5pt + luma(210),
        ..(if head > 0 { (table.header(..cells.slice(0, head).flatten()),) } else { () }),
        ..cells.slice(head).flatten(),
      )
    }
  } else if btype == "shape" {
    // Drawn as the page draws it, its words centered in its text box at the
    // page's 14px; a line, an arc or a bracket holds none, and with no words
    // its alt text names it. Turned inside its box, which keeps its place.
    // One the server's editor could not draw is its words alone.
    let inside = b.at("blocks", default: ())
    let words = {
      set text(size: 14 * px)
      set text(fill: rgb(b.ink)) if b.at("ink", default: none) != none
      for inner in inside {
        render_block(inner, theme: theme, offset: offset)
      }
    }
    if "svg" in b {
      let (svg, area) = (b.svg, b.text)
      let alt = if inside.len() == 0 and b.alt != "" { b.alt } else { none }
      block(rotate(b.rotation * 1deg, block(width: b.width * px, height: b.height * px, {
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
      grid(
        columns: columns.enumerate().map(((i, _)) => {
          let w = if i < widths.len() { widths.at(i) } else { 0 }
          if w > 0 { w * 1fr } else { 1fr }
        }),
        gutter: 12pt,
        ..columns.map(column => {
          for inner in column {
            render_block(inner, theme: theme, offset: offset)
          }
        }),
      )
    }
  } else if btype == "callout" {
    // The editor's panel: its kind's colour around it and washed through it.
    let color = rgb(b.at("color", default: "#64748b"))
    block(
      width: 100%,
      fill: color.lighten(90%),
      stroke: 0.6pt + color.lighten(50%),
      inset: (x: 10pt, y: 8pt),
      radius: 4pt,
      {
        for inner in b.at("blocks", default: ()) {
          render_block(inner, theme: theme, offset: offset)
        }
      },
    )
  } else {
    block(..outside(b), width: width_of(b), inside(b, par(render_runs(b.at("runs", default: ())))))
  }
}

// A picture or a shape at the left or right edge, at the top of the text,
// 16px from the text beside it and below it, and `held`, the blocks it holds,
// flowing beside it and on below it, as the page wraps them. Laid out by the
// package meander, kept under packages/; never hyphenated, which would make
// meander load another package to break the words.
#let wrap_around(b, held, theme: (:), offset: 0) = {
  import "@preview/meander:0.4.6"
  let object = render_block(b, theme: theme, offset: offset)
  let gap = 16 * px
  let side = if b.wrap.mode == "left" { left } else { right }
  let beside = if side == left { (right: gap) } else { (left: gap) }
  layout(region => {
    let height = measure(object, width: region.width).height
    // Room for it and the gap under it, on the next page where this one has
    // too little left; it starts at the top of that room.
    block(width: 100%, height: height + gap, breakable: false, below: 0pt)
    v(-(height + gap))
    meander.reflow({
      import meander: container, content, contour, opt, placed
      // What goes on below starts at the gap under it, as on the page.
      opt.placement.spacing(above: 0pt, below: 0pt)
      placed(top + side, boundary: contour.margin(..beside, bottom: gap), object)
      container(height: height + gap)
      content(hyphenate: false, {
        for inner in held {
          let drawn = render_block(inner, theme: theme, offset: offset)
          // Out of its block, which meander cannot part, so a paragraph or
          // a list goes on below from the line it reached. One with its own
          // space or indents it cannot part either way, and needs the space
          // around a paragraph said.
          if drawn.func() != block { drawn } else if drawn.body.func() != pad { drawn.body } else {
            block(above: 1.2em, below: 1.2em, drawn.body)
          }
        }
      })
    })
  })
}

// A document's blocks. A picture or a shape at an edge holds the `count`
// blocks after it; one behind or in front of the text is a marker the page
// draws it at (`layers`), taking no room.
#let render_blocks(blocks, theme: (:), offset: 0) = {
  let i = 0
  while i < blocks.len() {
    let b = blocks.at(i)
    let wrap = b.at("wrap", default: none)
    let count = 0
    if wrap == none {
      render_block(b, theme: theme, offset: offset)
    } else if wrap.mode == "left" or wrap.mode == "right" {
      count = calc.min(b.at("count", default: 0), blocks.len() - i - 1)
      wrap_around(b, blocks.slice(i + 1, i + 1 + count), theme: theme, offset: offset)
    } else {
      let body = render_block(b, theme: theme, offset: offset)
      [#metadata((front: wrap.mode == "front", x: wrap.x, y: wrap.y, body: body)) <layer>]
    }
    i += 1 + count
  }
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
