// Detailed task report: one task per page, its fields and its description,
// checklist and comments in the task page's order. All data arrives as ONE
// json string via sys.inputs (never interpolated into this source) — user
// text stays data. Every label arrives already localized in the payload, so
// this file is pure layout.
#import "_common.typ": page_setup, render_blocks, render_list, report_heading

#let payload = json(bytes(sys.inputs.at("data", default: "{}")))
#show: page_setup.with(payload)

// Each task is a heading and its sections headings under it, so the PDF's
// bookmarks list the tasks; a description's own headings sit below them.
#show heading.where(level: 1): set text(size: 16pt, weight: "bold")
#show heading.where(level: 1): set block(above: 0.5em, below: 0.5em)
#show heading.where(level: 2): set text(size: 11pt, weight: "bold")
#show heading.where(level: 2): set block(above: 1.6em, below: 0.8em)

// The task's fields side by side, two to a row: the label, then its value.
#let fields(pairs) = grid(
  columns: (auto, 1fr, auto, 1fr),
  column-gutter: (8pt, 16pt, 8pt),
  row-gutter: 0.75em,
  ..pairs.map(f => (text(fill: luma(90), weight: "bold", f.label), f.value)).flatten(),
)

#report_heading(payload)
#line(length: 100%, stroke: 0.5pt + luma(210))
#v(8pt)

#let tasks = payload.at("tasks", default: ())
#if tasks.len() == 0 [
  #emph(payload.at("empty_message", default: ""))
]

#for (idx, task) in tasks.enumerate() {
  if idx > 0 { pagebreak() }

  // The group the task is listed under, when the list was grouped.
  let group = task.at("group", default: none)
  if group != none {
    text(size: 9pt, fill: luma(110), weight: "medium", group)
    v(2pt)
  }
  heading(level: 1, task.at("title", default: ""))
  let project = task.at("project", default: "")
  if project != "" {
    text(size: 9pt, fill: luma(110), project)
  }
  v(6pt)

  // Fields next to each other share a grid; a section ends it.
  let pending = ()
  for part in task.at("parts", default: ()) + ((kind: "end"),) {
    let kind = part.at("kind", default: "field")
    if kind == "field" {
      pending.push((label: part.at("label", default: ""), value: part.at("value", default: "")))
      continue
    }
    if pending.len() > 0 {
      fields(pending)
      pending = ()
    }
    if kind == "end" { continue }
    heading(level: 2, part.at("label", default: ""))
    let items = part.at("items", default: ())
    if kind == "description" {
      if items.len() > 0 {
        render_blocks(items, offset: 2)
      } else {
        text(fill: luma(150), style: "italic", part.at("empty", default: ""))
      }
    } else if kind == "checklist" {
      render_list((
        checklist: true,
        items: items.map(step => (runs: ((text: step.at("text", default: "")),), checked: step.at("done", default: false))),
      ))
    } else if kind == "comments" {
      // A reply thread: each reply indented one level under its parent, as
      // the discussion reads on screen.
      for c in items {
        pad(left: c.at("depth", default: 0) * 1.4em, block(below: 1.2em)[
          #set par(spacing: 0.65em)
          #text(size: 9pt, fill: luma(110))[#strong(c.at("author", default: "")) · #c.at("date", default: "")]
          #render_blocks(c.at("blocks", default: ()), offset: 2)
        ])
      }
    }
  }
}
