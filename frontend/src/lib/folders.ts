/** The folders of one of an initiative's tools, as the tree they make. */

import { Folder } from "lucide-react";

import type { FolderRead } from "@/api/generated/initiativeAPI.schemas";

/** The mark a folder is drawn with, wherever one is named. */
export const FOLDER_ICON = Folder;

/** What a tool's list is open on: a folder and everything under it, the rows in
 *  no folder, or all of them. */
export const UNFILED = "none";
export type FolderPlace = number | typeof UNFILED | null;

export interface FolderNode {
  folder: FolderRead;
  children: FolderNode[];
}

/** The folders as a tree, siblings in the order given. */
export const folderTree = (folders: readonly FolderRead[]): FolderNode[] => {
  const nodes = new Map(
    folders.map((folder): [number, FolderNode] => [folder.id, { folder, children: [] }])
  );
  const top: FolderNode[] = [];
  for (const node of nodes.values()) {
    const parent = node.folder.parent_id === null ? undefined : nodes.get(node.folder.parent_id);
    (parent?.children ?? top).push(node);
  }
  return top;
};

/** The folders a thing is in, the top one first, as one line: "Trip / Day 1". */
export const folderPathText = (names: readonly string[]) => names.join(" / ");

/** The way down to a folder: the one at the top first, itself last. */
export const folderPath = (folders: readonly FolderRead[], id: number | null): FolderRead[] => {
  const byId = new Map(folders.map((folder) => [folder.id, folder]));
  const path: FolderRead[] = [];
  for (let at = id === null ? undefined : byId.get(id); at; ) {
    path.unshift(at);
    at = at.parent_id === null ? undefined : byId.get(at.parent_id);
  }
  return path;
};

/** Every folder with how deep it is, in the order a tree reads. */
export const foldersInOrder = (
  nodes: readonly FolderNode[],
  depth = 0
): { folder: FolderRead; depth: number }[] =>
  nodes.flatMap(({ folder, children }) => [
    { folder, depth },
    ...foldersInOrder(children, depth + 1),
  ]);

/** How many rows are in each folder and everything under it, from how many
 *  each holds itself. */
export const folderTotals = (
  nodes: readonly FolderNode[],
  own: Readonly<Record<number, number>>
): Map<number, number> => {
  const totals = new Map<number, number>();
  const count = ({ folder, children }: FolderNode): number => {
    const total = children.reduce((sum, child) => sum + count(child), own[folder.id] ?? 0);
    totals.set(folder.id, total);
    return total;
  };
  for (const node of nodes) count(node);
  return totals;
};
