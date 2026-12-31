/**
 * The pictures on a ribbon's commands: each is the thing a command works on,
 * in the ink around it, and what the command does to it, in the app's color.
 */
const ICONS = {
  table: ["M3 14.5h18M3 9v11h18V9M9 9v11M15 9v11", "M3 4h18v5H3z"],
  picture: ["M3 5h18v14H3z", "M3 17l5-5 4 4 3-3 6 5M15.5 9h.01"],
  shapes: ["M13 13h8v8h-8zM6.5 14a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z", "M12 2.5l5 8H7z"],
  drawing: ["M4 17l1-5L15 2l4 4L9 16z", "M3 21c3-2 5 1 8 0s5-1 9 0"],
  video: ["M3 5h18v14H3z", "M10 9l5 3-5 3z"],
  status: ["M3 4h8l9 9-8 8-9-9z", "M7.5 8.5h.01"],
  smartChip: [
    "M5 7h14a3 3 0 0 1 3 3v4a3 3 0 0 1-3 3H5a3 3 0 0 1-3-3v-4a3 3 0 0 1 3-3z",
    "M7 12h.01M11 12h7",
  ],
  embed: ["M3 4h18v16H3z", "M3 9h18M7 13h10M7 16.5h6"],
  widget: ["M4 4v16h16", "M9 16v-4M13 16V8M17 16v-6"],
  link: [
    "M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7",
    "M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7",
  ],
  symbol: ["M3.5 20H9v-3a6.5 6.5 0 1 1 6 0v3h5.5", "M12 8.5v5M9.5 11h5"],
  comment: ["M4 4.5h16v12h-9l-4.5 4v-4H4z", "M8 9h8M8 12.5h5"],
  footnote: ["M4 5h10M4 10h8", "M16.5 5.5 18.5 4v7M4 15h7M4 19h16"],
  blocks: ["M4 4h7v7H4zM4 14h7v6H4zM14 14h6v6h-6z", "M17 4v7M13.5 7.5h7"],
  textBox: ["M3 5h18v14H3z", "M8.5 9.5V8.5h7v1M12 8.5v7M10.5 15.5h3"],
  quote: ["M9 7h12M9 12h12M9 17h8", "M4 6v12"],
  codeBlock: ["M3 5h18v14H3z", "M9.5 9 6.5 12l3 3M14.5 9l3 3-3 3"],
  diagram: ["M3 4h7v6H3zM14 14h7v6h-7z", "M6.5 10v7H14M11.5 14.5 14 17l-2.5 2.5"],
  divider: ["M4 5h16M4 19h16", "M3 12h18"],
  date: ["M4 5h16v15H4zM4 9.5h16M8 3v4M16 3v4", "M9 14.5l2 2 4-4"],
  callout: ["M3 5h18v14H3z", "M7 9v6M11 10h6M11 14h4"],
  margins: ["M5 3h14v18H5z", "M8 3v18M16 3v18M5 6.5h14M5 17.5h14"],
  orientation: ["M12 7V3H3v13h3", "M9 10h12v10H9z"],
  paper: ["M8 7h12v14H8z", "M8 3.5h12M8 2v3M20 2v3M4 7v14M2.5 7h3M2.5 21h3"],
  columns: ["M4 4h7M4 8h7M4 12h7M4 16h7M4 20h7", "M14 4h7M14 8h7M14 12h7M14 16h7M14 20h7"],
  pageBreak: ["M6 3v6h12V3M6 21v-5h12v5", "M2 12.5h3M8 12.5h2.5M13.5 12.5H16M19 12.5h3"],
  columnBreak: ["M4 4h6v16H4z", "M14 4h6v9h-6M17 20v-7M14.5 17.5 17 20l2.5-2.5"],
  header: ["M5 3h14v18H5z", "M5 8h14M8 5.5h8"],
  footer: ["M5 3h14v18H5z", "M5 16h14M8 18.5h8"],
  headerFooter: ["M5 3h14v18H5z", "M8 6h8M8 18h8M5 8.5h14M5 15.5h14"],
  pageNumber: ["M5 3h14v18H5z", "M10.5 9.5 9.5 16M14.5 9.5l-1 6.5M8.5 11.5h7M8 14h7"],
  fileName: ["M5 3h9l5 5v13H5zM14 3v5h5", "M8 13h8M8 16.5h5"],
  firstPage: ["M9 7h11v14H9zM4 17V3h11", "M12 11h5"],
  evenPages: ["M3 4h8v16H3zM13 4h8v16h-8z", "M5.5 7.5h3M15.5 16.5h3"],
  closePart: ["M5 3h14v18H5z", "M9 9l6 6M15 9l-6 6"],
  indentLeft: ["M12 5h9M12 9.5h9M12 14h9M12 18.5h9", "M2.5 12H8M5.5 9l3 3-3 3"],
  indentRight: ["M3 5h9M3 9.5h9M3 14h9M3 18.5h9", "M21.5 12H16M18.5 9l-3 3 3 3"],
  spaceBefore: [
    "M11 4h10M11 13h10M11 17h10M11 21h10",
    "M5 4v9M2.5 6.5 5 4l2.5 2.5M2.5 10.5 5 13l2.5-2.5",
  ],
  spaceAfter: [
    "M11 3h10M11 7h10M11 11h10M11 20h10",
    "M5 11v9M2.5 13.5 5 11l2.5 2.5M2.5 17.5 5 20l2.5-2.5",
  ],
  layers: ["M12 12.5 3 8l9-4.5L21 8z", "M3 12.5l9 4.5 9-4.5M3 17l9 4.5 9-4.5"],
  forward: ["M3 9h12v12H3z", "M9 9V3h12v12h-6"],
  backward: ["M9 3h12v12H9z", "M9 9H3v12h12v-6"],
  align: ["M4 3v18", "M7 5h13v5H7zM7 14h8v5H7z"],
  group: ["M7 7h7v7H7zM11 14v3h6v-6h-3", "M3 5V3h2M19 3h2v2M21 19v2h-2M5 21H3v-2"],
  ungroup: ["M3 3h8v8H3z", "M13 13h8v8h-8z"],
  crop: ["M3 7h14v14", "M7 3v14h14"],
  formatPanel: ["M3 4h18v16H3z", "M14.5 4v16M17 8h1.5M17 11.5h1.5M17 15h1.5"],
  wrap: ["M3 4h18M3 20h18M15 9h6M15 14.5h6", "M3 8h9v8H3z"],
  dictate: ["M5 11a7 7 0 0 0 14 0M12 18v3", "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z"],
  find: ["M10 3.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM21 21l-6.3-6.3", "M7 10h6"],
  summary: ["M4 5h16M4 9.5h16", "M4 14h10M4 18.5h6"],
  writeMore: ["M4 5h16M4 10h9", "M4 15h16M4 20h10M17 7v6M14 10h6"],
  rewrite: [
    "M20 11A8 8 0 0 0 5.5 7L4 8.5M4 4v4.5h4.5",
    "M4 13a8 8 0 0 0 14.5 4l1.5-1.5M20 20v-4.5h-4.5",
  ],
  shorten: ["M4 6h16", "M4 12h10M4 18h5"],
  fix: ["M3 14 7 4l4 10M4.5 11h5", "M12 17l3 3 6-8"],
  translate: ["M3 6h10M8 3v3M11 6c-1 4-4 7-7 8M5 9c1 2 3 4 6 5", "M12 21l4.5-10L21 21M13.5 18h6"],
  page: ["M5 3h14v18H5z", "M8 7.5h8M8 11h8M8 14.5h8M8 18h4"],
  web: ["M3 4h18v16H3zM3 8h18", "M6 12h12M6 15.5h12"],
  read: ["M12 6c-2-1.5-5-2-9-2v14c4 0 7 .5 9 2 2-1.5 5-2 9-2V4c-4 0-7 .5-9 2z", "M12 6v14"],
  markdown: ["M2 6h20v12H2z", "M5.5 15V9l3 3.5L11.5 9v6M17 9v5.5M14.8 12.5l2.2 2.2 2.2-2.2"],
  colors: [
    "M12 3a9 9 0 1 0 0 18c1.5 0 2-1 1.5-2-.6-1.4.3-2.5 1.8-2.5H18a3 3 0 0 0 3-3C21 7 17 3 12 3z",
    "M7.5 11h.01M10 7.5h.01M15 7.5h.01",
  ],
  fonts: ["M2 19 7.5 5 13 19M4 14.5h7", "M18 12a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7zM21.5 12v7"],
  customize: [
    "M4 7h8M18 7h2M4 17h2M12 17h8",
    "M15 4.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM9 14.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z",
  ],
  save: ["M4 4h13l3 3v13H4z", "M8 4v5h7V4M8 20v-6h8v6"],
  fill: ["M5 12l7-7 7 7-7 7z", "M20.5 16v4M5 12h14"],
  borders: ["M4 4h16v16H4z", "M12 4v16M4 12h16"],
  delete: ["M3 4h13v13H3zM3 10.5h13M9.5 4v13", "M15 15l6 6M21 15l-6 6"],
  insertAbove: ["M3 13h18v8H3zM12 13v8", "M12 10V3M8.5 6.5 12 3l3.5 3.5"],
  insertBelow: ["M3 3h18v8H3zM12 3v8", "M12 14v7M8.5 17.5 12 21l3.5-3.5"],
  insertLeft: ["M13 3h8v18h-8zM13 12h8", "M10 12H3M6.5 8.5 3 12l3.5 3.5"],
  insertRight: ["M3 3h8v18H3zM3 12h8", "M14 12h7M17.5 8.5 21 12l-3.5 3.5"],
  merge: ["M3 5h18v14H3z", "M6 12h4M8.5 10l2 2-2 2M18 12h-4M15.5 10l-2 2 2 2"],
  split: ["M3 5h18v14H3z", "M12 5v14"],
  fitContents: ["M3 7h18v13H3zM12 7v13M3 13.5h18", "M3 3.5h18M5 2 3 3.5 5 5M19 2l2 1.5L19 5"],
  fitPage: ["M6 4h12v9H6zM9 7.5h6", "M3 18.5h18M5.5 16 3 18.5 5.5 21M18.5 16l2.5 2.5-2.5 2.5"],
  fixedWidth: ["M6 4v16M18 4v16", "M6 12h12M9 9.5 6.5 12 9 14.5M15 9.5l2.5 2.5-2.5 2.5"],
  fixedHeight: ["M4 6h16M4 18h16", "M12 6v12M9.5 9 12 6.5 14.5 9M9.5 15l2.5 2.5 2.5-2.5"],
  evenRows: ["M3 4h18v16H3z", "M3 9.3h18M3 14.7h18"],
  evenColumns: ["M3 4h18v16H3z", "M9 4v16M15 4v16"],
  sort: ["M13 5h4M13 10h6M13 15h8", "M6 4v16M3 17l3 3 3-3"],
  sortBack: ["M13 5h8M13 10h6M13 15h4", "M6 4v16M3 17l3 3 3-3"],
  function: ["M3 4h18v16H3z", "M16 8h-6l3 4-3 4h6"],
  computer: ["M3 4h18v12H3zM8 20h8", "M12 13V7M9.5 9.5 12 7l2.5 2.5"],
  files: ["M3 6h6l2 2.5h10V19H3z", "M7 16l3-3 2.5 2.5L14 14l3 2.5"],
  globe: [
    "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z",
    "M3 12h18M12 3c3.5 3.5 3.5 14.5 0 18M12 3c-3.5 3.5-3.5 14.5 0 18",
  ],
  camera: ["M3 7h4l2-3h6l2 3h4v13H3z", "M12 10a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7z"],
  library: ["M3 7h14v13H3zM7 7V3h14v13h-4", "M3 17l4-4 3 3 2-2 5 4"],
  pen: ["M9 14l-4 1 1-4 9-8 3 3z", "M3 20.5h18"],
} as const;

export type RibbonIconName = keyof typeof ICONS;

/** A picture in two lines: the thing, and what is done to it. */
export const TwoTone = ({
  thing,
  act,
  className,
}: {
  thing: string;
  act: string;
  className?: string;
}) => (
  <svg
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.5"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
    className={className}
  >
    <path d={thing} />
    <path d={act} className="stroke-primary" />
  </svg>
);

export const RibbonIcon = ({ name, className }: { name: RibbonIconName; className?: string }) => {
  const [thing, act] = ICONS[name];
  return <TwoTone thing={thing} act={act} className={className} />;
};
