/** How a table's line of Markdown is written, whatever holds its cells. */

/** Where a column's words are; undefined where the table doesn't say. */
export type ColumnAlign = "center" | "right" | undefined;

/** What is between the pipes of a row, without its outer two: a pipe within a
 *  cell is written `\|`. The spaces around each are kept. */
export const cellsIn = (row: string): string[] =>
  row.split(/(?<!\\)\|/).map((cell) => cell.replace(/\\\|/g, "|"));

/** A cell's words, with its pipes written as its own. */
export const escapeCell = (words: string) => words.replace(/\|/g, "\\|");

const between = (line: string) =>
  line
    .trim()
    .replace(/^\|/, "")
    .replace(/(?<!\\)\|$/, "");

/** The cells of a line that may leave its outer pipes out. */
export const rowCells = (line: string): string[] =>
  cellsIn(between(line)).map((cell) => cell.trim());

/** Each column's alignment in the line under a table's header: `:---:` is
 *  centered and `---:` right. */
export const readDivider = (line: string): ColumnAlign[] =>
  rowCells(line).map((mark) =>
    mark.endsWith(":") ? (mark.startsWith(":") ? "center" : "right") : undefined
  );

const ALIGN_MARKS = { center: ":---:", right: "---:" };
export const writeDivider = (aligns: readonly ColumnAlign[]) =>
  `| ${aligns.map((align) => (align ? ALIGN_MARKS[align] : "---")).join(" | ")} |`;
