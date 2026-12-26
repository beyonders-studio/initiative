import { ChevronRight, CircleOff, Layers } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import type { FolderRead } from "@/api/generated/initiativeAPI.schemas";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import {
  FOLDER_ICON,
  type FolderNode,
  type FolderPlace,
  folderPath,
  folderTotals,
  folderTree,
  UNFILED,
} from "@/lib/folders";
import { getItem, setItem } from "@/lib/storage";
import { Button } from "@/ui/button";
import { ContextMenuArea } from "@/ui/context-menu";
import { cn } from "@/ui/lib/utils";
import { RowActionsContextMenu, RowActionsMenu } from "@/ui/row-actions-menu";

import { useFolderRowDrag } from "./FolderDragArea";

const MAX_INDENT = 6;

/** Which folders are open in the tree, kept on the device by community. */
const useExpanded = (openPath: readonly FolderRead[]) => {
  const key = `folder-tree-expanded:${useActiveCommunityId()}`;
  const [expanded, setExpanded] = useState<ReadonlySet<number>>(() => {
    try {
      return new Set(JSON.parse(getItem(key) ?? "[]") as number[]);
    } catch {
      return new Set();
    }
  });
  useEffect(() => {
    void setItem(key, JSON.stringify([...expanded]));
  }, [key, expanded]);
  // The folder open is in sight, however it was come to.
  const above = openPath
    .slice(0, -1)
    .map(({ id }) => id)
    .join();
  useEffect(() => {
    if (above) setExpanded((prev) => new Set([...prev, ...above.split(",").map(Number)]));
  }, [above]);
  const toggle = (id: number) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  return { expanded, toggle };
};

export type FolderBrowseProps = {
  folders: FolderRead[];
  /** How many rows each folder holds itself, and how many are in none, under
   *  the list's other filters. */
  counts: Readonly<Record<number, number>>;
  unfiledCount: number;
  place: FolderPlace;
  onOpen: (place: FolderPlace) => void;
  /** A folder's menu entries, for whoever may change it. */
  items: ((folder: FolderRead) => ReactNode) | null;
};

/** A folder's right-click menu, and a long press's, by its `data-menu-item`. */
const useFolderMenu = (folders: FolderRead[], items: FolderBrowseProps["items"]) => {
  const byId = new Map(folders.map((folder) => [String(folder.id), folder]));
  return (key: string) => {
    const folder = items ? byId.get(key) : undefined;
    return folder && items ? <RowActionsContextMenu>{items(folder)}</RowActionsContextMenu> : null;
  };
};

/** The folders as a tree: all the tool's rows, each folder with how many are in
 *  it and under it, and the rows in none. */
export const FolderTreeView = ({
  folders,
  counts,
  unfiledCount,
  place,
  onOpen,
  items,
}: FolderBrowseProps) => {
  const { t } = useTranslation("common");
  const folderMenu = useFolderMenu(folders, items);
  const { expanded, toggle } = useExpanded(
    folderPath(folders, typeof place === "number" ? place : null)
  );
  const tree = folderTree(folders);
  const totals = folderTotals(tree, counts);
  const all = tree.reduce((sum, { folder }) => sum + (totals.get(folder.id) ?? 0), unfiledCount);

  const draw = (nodes: readonly FolderNode[], depth: number): ReactNode =>
    nodes.map(({ folder, children }) => {
      const open = expanded.has(folder.id);
      return (
        <li key={folder.id}>
          <FolderRow
            place={folder.id}
            name={folder.name}
            icon={<FOLDER_ICON className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />}
            count={totals.get(folder.id) ?? 0}
            current={place === folder.id}
            onOpen={onOpen}
            canChange={items !== null}
            toggle={
              children.length > 0 ? (
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-7 w-6 shrink-0"
                  onClick={() => toggle(folder.id)}
                  aria-expanded={open}
                  aria-label={t(open ? "folders.collapse" : "folders.expand", {
                    name: folder.name,
                  })}
                >
                  <ChevronRight
                    className={cn("h-4 w-4 transition-transform", open && "rotate-90")}
                  />
                </Button>
              ) : null
            }
            menu={
              items ? (
                <RowActionsMenu
                  subject={folder.name}
                  className="opacity-0 focus-within:opacity-100 group-hover/folder:opacity-100 has-data-[state=open]:opacity-100 [&_button]:h-7 [&_button]:w-7"
                >
                  {items(folder)}
                </RowActionsMenu>
              ) : undefined
            }
          />
          {open && children.length > 0 ? (
            <ul className={cn("space-y-0.5", depth < MAX_INDENT && "pl-3")}>
              {draw(children, depth + 1)}
            </ul>
          ) : null}
        </li>
      );
    });

  return (
    <ContextMenuArea menu={folderMenu}>
      <ul className="space-y-0.5 p-2">
        <li>
          <FolderRow
            place={null}
            name={t("folders.all")}
            icon={<Layers className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />}
            count={all}
            current={place === null}
            onOpen={onOpen}
            canChange={items !== null}
          />
        </li>
        {draw(tree, 1)}
        <li>
          <FolderRow
            place={UNFILED}
            name={t("folders.unfiled")}
            icon={<CircleOff className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />}
            count={unfiledCount}
            current={place === UNFILED}
            onOpen={onOpen}
            canChange={items !== null}
          />
        </li>
      </ul>
    </ContextMenuArea>
  );
};

const FolderRow = ({
  place,
  name,
  icon,
  count,
  current,
  onOpen,
  canChange,
  toggle,
  menu,
}: {
  place: FolderPlace;
  name: string;
  icon: ReactNode;
  count: number;
  current: boolean;
  onOpen: (place: FolderPlace) => void;
  canChange: boolean;
  toggle?: ReactNode;
  menu?: ReactNode;
}) => {
  const row = useFolderRowDrag(place, canChange);
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: a mouse's shortcut for "Move"
    <div
      ref={row.ref}
      data-menu-item={typeof place === "number" ? place : undefined}
      onMouseDown={row.onMouseDown}
      className={cn(
        "group/folder flex items-center rounded-md transition-colors hover:bg-accent",
        current && "bg-accent",
        row.receiving && "ring-2 ring-primary ring-inset",
        row.dragging && "opacity-50"
      )}
    >
      {toggle ?? <span className="w-6 shrink-0" />}
      <button
        type="button"
        aria-current={current || undefined}
        onClick={() => onOpen(place)}
        className="flex min-w-0 flex-1 items-center gap-2 rounded-md py-1.5 pr-2 text-sm"
      >
        {icon}
        <span className="min-w-0 flex-1 truncate text-left">{name}</span>
        <span className="shrink-0 text-muted-foreground text-xs tabular-nums">{count}</span>
      </button>
      {menu ?? (canChange ? <span className="w-7 shrink-0" /> : null)}
    </div>
  );
};

/** The folders on a phone: the way down to the one open, each step a way back
 *  to it, then the folders in it. */
export const FolderTrail = ({
  folders,
  counts,
  unfiledCount,
  place,
  onOpen,
  items,
}: FolderBrowseProps) => {
  const { t } = useTranslation("common");
  const folderMenu = useFolderMenu(folders, items);
  const path = folderPath(folders, typeof place === "number" ? place : null);
  const here = path.at(-1) ?? null;
  const totals = folderTotals(folderTree(folders), counts);
  const inside =
    place === UNFILED
      ? []
      : folders
          .filter(({ parent_id }) => parent_id === (here?.id ?? null))
          .map((folder): [FolderPlace, string, number] => [
            folder.id,
            folder.name,
            totals.get(folder.id) ?? 0,
          ]);
  if (place === null) inside.push([UNFILED, t("folders.unfiled"), unfiledCount]);
  const steps: [FolderPlace, string][] = [
    [null, t("folders.all")],
    ...path.map((folder): [FolderPlace, string] => [folder.id, folder.name]),
    ...(place === UNFILED ? [[UNFILED, t("folders.unfiled")] as [FolderPlace, string]] : []),
  ];

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-1">
        <nav aria-label={t("folders.heading")} className="min-w-0 flex-1">
          <ol className="flex flex-wrap items-center gap-1 text-sm">
            {steps.map(([to, name], index) => {
              const last = index === steps.length - 1;
              return (
                <li key={to ?? "all"} className="flex min-w-0 items-center gap-1">
                  {index > 0 ? (
                    <ChevronRight className="h-3.5 w-3.5 shrink-0 opacity-60" aria-hidden />
                  ) : null}
                  <button
                    type="button"
                    aria-current={last || undefined}
                    onClick={() => onOpen(to)}
                    className={cn(
                      "max-w-40 truncate py-1",
                      last ? "font-medium" : "text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {name}
                  </button>
                </li>
              );
            })}
          </ol>
        </nav>
        {here && items ? <RowActionsMenu subject={here.name}>{items(here)}</RowActionsMenu> : null}
      </div>
      {inside.length > 0 ? (
        <ContextMenuArea menu={folderMenu}>
          <div className="-mx-4 flex gap-1.5 overflow-x-auto px-4 pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            {inside.map(([to, name, count]) => (
              <button
                key={to}
                type="button"
                data-menu-item={typeof to === "number" ? to : undefined}
                onClick={() => onOpen(to)}
                className="inline-flex shrink-0 items-center gap-1 rounded-md border bg-background px-2 py-1 font-medium text-xs hover:bg-accent"
              >
                {to === UNFILED ? null : <FOLDER_ICON className="h-3 w-3" aria-hidden />}
                {name}
                <span className="tabular-nums opacity-70">{count}</span>
              </button>
            ))}
          </div>
        </ContextMenuArea>
      ) : null}
    </div>
  );
};
