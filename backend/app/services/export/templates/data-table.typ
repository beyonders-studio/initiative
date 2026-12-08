// Table export template: a report's heading, an optional description, and
// its rows under a header that repeats on every page. The column set comes
// from the payload (key/label, optional width hint), so any source with a
// columns/rows payload — tasks, a project, a calendar's events — renders
// without a template of its own. All data arrives as ONE json string via
// sys.inputs (never interpolated into this source) — user text stays data;
// headers and the empty-state message arrive already localized.
#import "_common.typ": data_table, page_setup, report_heading

#let payload = json(bytes(sys.inputs.at("data", default: "{}")))
#show: page_setup.with(payload, margin: (x: 1.5cm, y: 1.8cm), size: 9pt)

#let rows = payload.at("rows", default: ())
#let description = payload.at("description", default: "")

#report_heading(payload)

#if description != "" [
  #block(inset: (x: 8pt, y: 6pt), fill: luma(248), radius: 3pt, width: 100%, description)
  #v(4pt)
]

#if rows.len() == 0 [
  #emph(payload.at("empty_message", default: ""))
] else [
  #data_table(payload.at("columns", default: ()), rows)
]
