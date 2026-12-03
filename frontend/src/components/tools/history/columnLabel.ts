/**
 * What an item's columns, and the things filed on it, are called where its
 * changes are told: in its history, and in the activity feed.
 */

import { useCallback } from "react";
import { useTranslation } from "react-i18next";

/** What one of the item's own columns is called, or nothing for one the
 *  history leaves out: bookkeeping nobody edits. */
export type ColumnLabel = (column: string) => string | undefined;

/**
 * What the item's columns are called: by `own` where its kind names them
 * itself (a plug-in's declared fields), else as the app already words the
 * field (its groupings, its filters), else as the history does. A column
 * none of them names is left out.
 */
export const useColumnLabel = (own?: ColumnLabel): ColumnLabel => {
  const { t } = useTranslation(["history", "layouts", "dashboards"]);
  return useCallback(
    (column: string) => {
      const named = own?.(column);
      if (named !== undefined) return named || undefined;
      const keys = [
        `layouts:groupings.fields.${column}`,
        `dashboards:filterField.${column}`,
        `history:fields.${column}`,
      ];
      return (
        (t as unknown as (keys: string[], options: object) => string)(keys, {
          defaultValue: "",
        }) || undefined
      );
    },
    [own, t]
  );
};
