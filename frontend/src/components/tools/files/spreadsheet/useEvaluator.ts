import { useEffect, useMemo, useRef, useState } from "react";

import { keyOf } from "@/lib/spreadsheet/coords";
import {
  type CellResult,
  type Evaluator,
  type EvaluatorWorkbook,
  isFormula,
  plainResult,
} from "@/lib/spreadsheet/formula";
import { FormulaSession, type SheetResults } from "@/lib/spreadsheet/formulaSession";

export interface GridEvaluator extends Evaluator {
  /** Whether the formulas have been worked out once. */
  ready: boolean;
}

const NONE: ReadonlyMap<string, CellResult> = new Map();

/** The formulas of the spreadsheet on screen, worked out in a worker that runs
 *  while it is open. A cell keeps its last result until the next arrives. */
export const useEvaluator = (workbook: EvaluatorWorkbook): GridEvaluator => {
  const [answered, setAnswered] = useState<SheetResults | null>(null);
  const session = useRef<FormulaSession | null>(null);
  useEffect(() => {
    const opened = new FormulaSession(setAnswered);
    session.current = opened;
    return () => {
      opened.close();
      session.current = null;
    };
  }, []);
  useEffect(() => session.current?.sync(workbook), [workbook]);

  return useMemo(() => {
    const results = (id: string) => answered?.get(id) ?? NONE;
    return {
      ready: answered !== null,
      results,
      evaluate: (row, col, sheetId = workbook.activeSheetId) => {
        const key = keyOf(row, col);
        const sheet = workbook.sheets.find((each) => each.id === sheetId);
        const raw = sheet?.cells.get(key) ?? null;
        if (raw !== null && !isFormula(raw)) return plainResult(raw);
        return results(sheetId).get(key) ?? plainResult(null);
      },
    };
  }, [answered, workbook]);
};
