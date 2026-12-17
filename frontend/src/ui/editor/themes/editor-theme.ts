import type { EditorThemeClasses } from "lexical";

import { PRIMARY_TEXT, SECONDARY_TEXT } from "@/ui/lib/theme-colors";

import "./editor-theme.css";

// The text styles take their fonts and colors from the file's theme. Outside
// a file its variables are unset, so each falls back to the text around it.
const HEADING_FONT = "[font-family:var(--theme-heading)]";

export const editorTheme: EditorThemeClasses = {
  ltr: "text-left",
  rtl: "text-right",
  title: `${HEADING_FONT} ${PRIMARY_TEXT} scroll-m-20 text-5xl font-bold tracking-tight md:text-6xl mt-6 first:mt-0`,
  subtitle: `[font-family:var(--theme-body)] ${SECONDARY_TEXT} text-xl leading-8 mt-2 first:mt-0`,
  heading: {
    h1: `${HEADING_FONT} ${PRIMARY_TEXT} scroll-m-20 text-4xl font-extrabold tracking-tight md:text-5xl mt-6 first:mt-0`,
    h2: `${HEADING_FONT} ${PRIMARY_TEXT} scroll-m-20 border-b pb-2 text-3xl font-semibold tracking-tight mt-6 first:mt-0`,
    h3: `${HEADING_FONT} scroll-m-20 text-2xl font-semibold tracking-tight mt-6 first:mt-0`,
    h4: `${HEADING_FONT} scroll-m-20 text-xl font-semibold tracking-tight mt-6 first:mt-0`,
    h5: `${HEADING_FONT} scroll-m-20 text-lg font-semibold tracking-tight mt-6 first:mt-0`,
    h6: `${HEADING_FONT} scroll-m-20 text-base font-semibold tracking-tight mt-6 first:mt-0`,
  },
  paragraph: "leading-7 [&:not(:first-child)]:mt-6",
  quote: "mt-6 border-l-2 pl-6 italic",
  callout: "EditorTheme__callout",
  excalidraw: "inline-block max-w-full",
  link: "text-blue-600 hover:underline hover:cursor-pointer",
  list: {
    checklist: "relative",
    listitem: "mx-8",
    listitemChecked:
      'relative mx-2 px-6 list-none outline-none before:content-[""] before:w-4 before:h-4 before:top-[calc(0.125rem_+_var(--first-line-shift,0px))] before:left-0 before:cursor-pointer before:block before:bg-cover before:absolute before:border before:border-primary before:rounded before:bg-primary before:bg-no-repeat after:content-[""] after:cursor-pointer after:border-white after:border-solid after:absolute after:block after:top-[calc(6px_+_var(--first-line-shift,0px))] after:w-[3px] after:left-[7px] after:right-[7px] after:h-[6px] after:rotate-45 after:border-r-2 after:border-b-2 after:border-l-0 after:border-t-0',
    listitemUnchecked:
      'relative mx-2 px-6 list-none outline-none before:content-[""] before:w-4 before:h-4 before:top-[calc(0.125rem_+_var(--first-line-shift,0px))] before:left-0 before:cursor-pointer before:block before:bg-cover before:absolute before:border before:border-primary before:rounded',
    nested: {
      listitem: "list-none before:hidden after:hidden",
    },
    ol: "m-0 p-0 list-decimal [&>li]:mt-2",
    olDepth: [
      "list-outside !list-decimal",
      "list-outside !list-[upper-roman]",
      "list-outside !list-[lower-roman]",
      "list-outside !list-[upper-alpha]",
      "list-outside !list-[lower-alpha]",
    ],
    ul: "m-0 p-0 list-outside [&>li]:mt-2",
    ulDepth: [
      "list-outside !list-disc",
      "list-outside !list-disc",
      "list-outside !list-disc",
      "list-outside !list-disc",
      "list-outside !list-disc",
    ],
  },
  text: {
    bold: "font-bold",
    code: "bg-secondary p-1 rounded-md",
    italic: "italic",
    strikethrough: "line-through",
    subscript: "sub",
    superscript: "sup",
    underline: "underline",
    underlineStrikethrough: "[text-decoration:underline_line-through]",
  },
  image: "relative inline-block user-select-none cursor-default editor-image",
  inlineImage: "relative inline-block user-select-none cursor-default inline-editor-image",
  keyword: "text-purple-900 font-bold",
  shape: "inline-block align-middle",
  code: "EditorTheme__code",
  codeHighlight: {
    atrule: "EditorTheme__tokenAttr",
    attr: "EditorTheme__tokenAttr",
    boolean: "EditorTheme__tokenProperty",
    builtin: "EditorTheme__tokenSelector",
    cdata: "EditorTheme__tokenComment",
    char: "EditorTheme__tokenSelector",
    class: "EditorTheme__tokenFunction",
    "class-name": "EditorTheme__tokenFunction",
    comment: "EditorTheme__tokenComment",
    constant: "EditorTheme__tokenProperty",
    deleted: "EditorTheme__tokenProperty",
    doctype: "EditorTheme__tokenComment",
    entity: "EditorTheme__tokenOperator",
    function: "EditorTheme__tokenFunction",
    important: "EditorTheme__tokenVariable",
    inserted: "EditorTheme__tokenSelector",
    keyword: "EditorTheme__tokenAttr",
    namespace: "EditorTheme__tokenVariable",
    number: "EditorTheme__tokenProperty",
    operator: "EditorTheme__tokenOperator",
    prolog: "EditorTheme__tokenComment",
    property: "EditorTheme__tokenProperty",
    punctuation: "EditorTheme__tokenPunctuation",
    regex: "EditorTheme__tokenVariable",
    selector: "EditorTheme__tokenSelector",
    string: "EditorTheme__tokenSelector",
    symbol: "EditorTheme__tokenProperty",
    tag: "EditorTheme__tokenProperty",
    url: "EditorTheme__tokenOperator",
    variable: "EditorTheme__tokenVariable",
  },
  characterLimit: "!bg-destructive/50",
  table: "EditorTheme__table w-full overflow-scroll border-collapse",
  // A cell's text keeps its spacing at whatever size the cell sets, and sits
  // at its top unless the cell says otherwise, as Word and every export have it.
  tableCell:
    "EditorTheme__tableCell min-w-24 relative border px-4 py-2 text-left align-top [&[align=center]]:text-center [&[align=right]]:text-right [&>p]:leading-[1.75]",
  tableCellActionButton:
    "EditorTheme__tableCellActionButton bg-background block border-0 rounded-2xl w-5 h-5 text-foreground cursor-pointer",
  tableCellActionButtonContainer:
    "EditorTheme__tableCellActionButtonContainer block right-1 top-1.5 absolute z-10 w-5 h-5",
  tableCellEditing: "EditorTheme__tableCellEditing rounded-sm shadow-sm",
  tableCellHeader:
    "EditorTheme__tableCellHeader bg-muted border px-4 py-2 text-left align-top font-bold [&[align=center]]:text-center [&[align=right]]:text-right [&>p]:leading-[1.75]",
  tableCellPrimarySelected:
    "EditorTheme__tableCellPrimarySelected border border-primary border-solid block h-[calc(100%-2px)] w-[calc(100%-2px)] absolute -left-[1px] -top-[1px] z-10 ",
  tableCellResizer:
    "EditorTheme__tableCellResizer absolute -right-1 h-full w-2 cursor-ew-resize z-10 top-0",
  tableCellSelected: "EditorTheme__tableCellSelected bg-muted",
  tableCellSortedIndicator:
    "EditorTheme__tableCellSortedIndicator block opacity-50 bsolute bottom-0 left-0 w-full h-1 bg-muted",
  tableResizeRuler:
    "EditorTheme__tableCellResizeRuler block absolute w-[1px] h-full bg-primary top-0",
  tableScrollableWrapper: "overflow-x-auto",
  tableRowStriping: "EditorTheme__tableRowStriping m-0 border-t p-0 even:bg-muted",
  tableSelected: "EditorTheme__tableSelected ring-2 ring-primary ring-offset-2",
  tableSelection: "EditorTheme__tableSelection bg-transparent",
  layoutItem: "border border-dashed px-4 py-2",
  layoutContainer: "grid gap-2.5 my-2.5 mx-0",
  autocomplete: "text-muted-foreground",
  blockCursor: "EditorTheme__blockCursor",
  embedBlock: {
    base: "user-select-none",
    focus: "ring-2 ring-primary ring-offset-2",
  },
  hr: 'p-0.5 border-none my-3 mx-0 cursor-pointer after:content-[""] after:block after:h-0.5 after:bg-muted selected:ring-2 selected:ring-primary selected:ring-offset-2 selected:user-select-none',
  pageBreak: "EditorTheme__pageBreak",
  indent: "[--lexical-indent-base-value:40px]",
  mark: "",
  markOverlap: "",
};
