/**
 * One spreadsheet cell's history: each change to it, newest first, with who
 * made it, when, and what the cell held after it.
 */

import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { useCellHistory } from "@/hooks/useHistory";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";
import { formatDateTime } from "@/ui/lib/formatDate";
import { Skeleton } from "@/ui/skeleton";
import { StatusMessage } from "@/ui/status-message";

import { Who } from "./VersionChanges";

/** A cell of a spreadsheet: its sheet's id, its key in the sheet's cells
 *  (`rowId:colId`), how it is named (`B4`), and how a value it held reads
 *  (a formula as the sheet shows it now). */
export type CellRef = {
  sheet: string;
  cell: string;
  label: string;
  show: (value: string | number | boolean) => string;
};

/** The history of `cell` (none: closed) in the spreadsheet `itemId`. */
export const CellHistoryDialog = ({
  kind,
  itemId,
  cell,
  onClose,
}: {
  kind: string;
  itemId: number;
  cell: CellRef | null;
  onClose: () => void;
}) => {
  const { t } = useTranslation("history");
  const changes = useCellHistory(
    kind,
    itemId,
    cell ? { sheet: cell.sheet, cell: cell.cell } : null
  );

  let list: ReactNode;
  if (changes.isPending) {
    list = <Skeleton className="h-24 w-full" />;
  } else if (changes.isError) {
    list = <StatusMessage title={t("cell.loadError")} onRetry={() => void changes.refetch()} />;
  } else if (!changes.data.items.length) {
    list = <p className="text-muted-foreground text-sm">{t("cell.empty")}</p>;
  } else {
    list = (
      <ol className="flex flex-col gap-3">
        {changes.data.items.map((change) => (
          <li key={change.id} className="flex flex-col gap-0.5">
            <p className="text-muted-foreground text-xs">
              {formatDateTime(change.occurred_at)}
              {" · "}
              <Who
                editors={change.install_id === null ? change.editors : []}
                installs={change.install_id === null ? [] : [change.install_id]}
                swept={change.install_id === null && change.editors.length === 0}
              />
            </p>
            <p className="break-words text-sm">
              {change.value === null || change.value === "" ? (
                <span className="text-muted-foreground">{t("cell.blank")}</span>
              ) : (
                cell?.show(change.value)
              )}
            </p>
          </li>
        ))}
      </ol>
    );
  }

  return (
    <Dialog open={cell !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("cell.title", { cell: cell?.label ?? "" })}</DialogTitle>
          <DialogDescription>{t("cell.description")}</DialogDescription>
        </DialogHeader>
        <DialogBody>{list}</DialogBody>
      </DialogContent>
    </Dialog>
  );
};
