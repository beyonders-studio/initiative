import { useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { toast } from "@/lib/mascotToast";
import type { CellPos } from "@/lib/spreadsheet/bounds";
import { type CellValue, keyOf } from "@/lib/spreadsheet/coords";
import { parseCellInput } from "@/lib/spreadsheet/csv";
import {
  type CellMatch,
  type FindOptions,
  findInCells,
  replaceAllInCells,
  replaceInValue,
} from "@/lib/spreadsheet/find";
import { SPREADSHEET_ORIGINS } from "@/lib/spreadsheet/origins";
import type { Find } from "@/ui/find-bar";

import type { SpreadsheetCellsStore } from "./useSpreadsheetCells";

/** Stable empty result so a find with no query doesn't churn its memos. */
const EMPTY_MATCHES: CellMatch[] = [];

interface UseSpreadsheetFindArgs {
  readOnly: boolean;
  cells: ReadonlyMap<string, CellValue>;
  focus: CellPos;
  selectCell: (row: number, col: number) => void;
  sheetId: string | null;
  setInputsOn: SpreadsheetCellsStore["setInputsOn"];
}

/** Find & replace on the sheet on screen, with nothing to find until there is
 *  a query. */
export const useSpreadsheetFind = ({
  readOnly,
  cells,
  focus,
  selectCell,
  sheetId,
  setInputsOn,
}: UseSpreadsheetFindArgs): Find => {
  const { t } = useTranslation(["files", "ui"]);
  const [query, setQuery] = useState("");
  const [replacement, setReplacement] = useState("");
  const [replacing, setReplacing] = useState(false);
  const [asked, setAsked] = useState(0);
  const [options, setOptions] = useState<FindOptions>({ matchCase: false, wholeCell: false });

  const matches = useMemo(
    () => (query ? findInCells(cells, query, options) : EMPTY_MATCHES),
    [query, options, cells]
  );

  // Where the cursor sits among the matches: an index, or -1 off them.
  const current = useMemo(
    () => matches.findIndex((m) => m.row === focus.row && m.col === focus.col),
    [matches, focus.row, focus.col]
  );

  // Step to the next (or previous) match and put the cursor on it, wrapping
  // at the ends the way a find always has.
  const step = useCallback(
    (delta: 1 | -1) => {
      if (matches.length === 0) return;
      // Not on a match yet: step forward to the first one after the cursor.
      const from =
        current >= 0
          ? current
          : delta === 1
            ? matches.findIndex(
                (m) => m.row > focus.row || (m.row === focus.row && m.col >= focus.col)
              )
            : -1;
      const base = from >= 0 ? from : delta === 1 ? -1 : 0;
      const next =
        current >= 0 || from < 0 ? (base + delta + matches.length) % matches.length : base;
      const target = matches[next];
      if (!target) return;
      selectCell(target.row, target.col);
    },
    [matches, current, focus.row, focus.col, selectCell]
  );

  const replace = useCallback(() => {
    if (readOnly || matches.length === 0) return;
    const on = matches[current];
    if (!on) {
      step(1);
      return;
    }
    const next = replaceInValue(
      cells.get(keyOf(on.row, on.col)) ?? null,
      query,
      replacement,
      options
    );
    if (next === null || !sheetId) return;
    setInputsOn(sheetId, [[keyOf(on.row, on.col), parseCellInput(next)]]);
    step(1);
  }, [readOnly, matches, current, cells, query, replacement, options, sheetId, setInputsOn, step]);

  const replaceAll = useCallback(() => {
    if (readOnly || !sheetId) return;
    const writes = replaceAllInCells(cells, query, replacement, options, parseCellInput);
    const count = Object.keys(writes).length;
    if (count === 0) return;
    setInputsOn(
      sheetId,
      Object.entries(writes).map(([key, input]) => [key, input ?? { value: null }]),
      SPREADSHEET_ORIGINS.BULK
    );
    toast.success(t("spreadsheet.find.replaced", { count }));
  }, [readOnly, cells, query, replacement, options, sheetId, setInputsOn, t]);

  // Stable: the grid's own keys ask for it.
  const ask = useCallback(() => setAsked((times) => times + 1), []);

  return {
    query,
    setQuery,
    replacement,
    setReplacement,
    toggles: [
      {
        id: "matchCase",
        label: t("ui:find.matchCase"),
        checked: options.matchCase,
        onCheckedChange: (matchCase) => setOptions((o) => ({ ...o, matchCase })),
      },
      {
        id: "wholeCell",
        label: t("spreadsheet.find.wholeCell"),
        checked: options.wholeCell,
        onCheckedChange: (wholeCell) => setOptions((o) => ({ ...o, wholeCell })),
      },
    ],
    matchCount: matches.length,
    matchIndex: current + 1,
    step,
    replace,
    replaceAll,
    replacing,
    setReplacing,
    focusKey: asked,
    ask,
  };
};
