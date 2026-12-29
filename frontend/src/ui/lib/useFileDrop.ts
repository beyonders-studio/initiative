import { type DragEvent, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { host } from "@/ui/host";
import { matchesAccept } from "@/ui/lib/fileUtils";

/** A file dropped or picked, with the folders it was in, the top one first:
 *  none for a loose file. */
export interface DroppedFile {
  file: File;
  folders: string[];
}

/** What a computer leaves in a folder that nobody put there. */
const CLUTTER = new Set(["thumbs.db", "desktop.ini"]);
const isClutter = (name: string) => name.startsWith(".") || CLUTTER.has(name.toLowerCase());

/** A folder's entries: a browser hands them back in batches, until one is
 *  empty. */
const entriesOf = (folder: FileSystemDirectoryEntry) =>
  new Promise<FileSystemEntry[]>((resolve, reject) => {
    const reader = folder.createReader();
    const all: FileSystemEntry[] = [];
    const next = () =>
      reader.readEntries((batch) => {
        if (batch.length === 0) resolve(all);
        else {
          all.push(...batch);
          next();
        }
      }, reject);
    next();
  });

/** The files under an entry, each with the folders it is in. */
const walk = async (entry: FileSystemEntry, folders: string[]): Promise<DroppedFile[]> => {
  if (entry.isFile) {
    const file = await new Promise<File>((resolve, reject) =>
      (entry as FileSystemFileEntry).file(resolve, reject)
    );
    return [{ file, folders }];
  }
  const inside = [...folders, entry.name];
  const children = await entriesOf(entry as FileSystemDirectoryEntry);
  const found = await Promise.all(
    children.filter((child) => !isClutter(child.name)).map((child) => walk(child, inside))
  );
  return found.flat();
};

/** Files from a file field, a folder picker's with the folders each was in:
 *  the folder picked, and the ones inside it, as a drop walks them. */
export const pickedFiles = (list: FileList | null): DroppedFile[] =>
  Array.from(list ?? [])
    .map((file) => ({ file, folders: file.webkitRelativePath.split("/").slice(0, -1) }))
    .filter(
      ({ file, folders }) =>
        folders.length === 0 || ![file.name, ...folders.slice(1)].some(isClutter)
    );

/** Whether this browser can pick a whole folder. */
export const canPickFolders =
  typeof document !== "undefined" && "webkitdirectory" in document.createElement("input");

interface FileDropOptions {
  /**
   * An `accept` list of extensions. A file picker filters by it itself; a file
   * dragged from the desktop skips the picker, so a drop is checked here, and a
   * drop with nothing acceptable in it says so rather than doing nothing.
   */
  accept?: string;
}

/**
 * Make an element a place to drop files from outside the page.
 *
 * Spread `handlers` on the element and draw an overlay while `dragging`. A
 * counter rather than a boolean tracks the drag, because `dragenter` and
 * `dragleave` fire for every child the cursor crosses and a boolean would
 * flicker the overlay off over each one.
 *
 * A drag that began on the page — a picture, a link, a selection — is not files
 * arriving, whatever the browser puts in its types list, so only a drag that
 * started elsewhere is taken.
 *
 * A dropped folder arrives as the files in it, at any depth, each with the
 * folders it was in; what a computer leaves in folders unasked is skipped.
 */
export const useFileDrop = (
  enabled: boolean,
  onFiles: (files: DroppedFile[]) => void,
  { accept }: FileDropOptions = {}
) => {
  const { t } = useTranslation("ui");
  const depth = useRef(0);
  const internalDrag = useRef(false);
  const [dragging, setDragging] = useState(false);

  const hasFiles = (event: DragEvent) =>
    enabled && !internalDrag.current && Array.from(event.dataTransfer.types).includes("Files");

  const handlers = {
    onDragStart: () => {
      internalDrag.current = true;
    },
    onDragEnd: () => {
      internalDrag.current = false;
    },
    onDragEnter: (event: DragEvent) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      depth.current += 1;
      setDragging(true);
    },
    onDragOver: (event: DragEvent) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    },
    onDragLeave: (event: DragEvent) => {
      if (!hasFiles(event)) return;
      depth.current = Math.max(0, depth.current - 1);
      if (depth.current === 0) setDragging(false);
    },
    onDrop: (event: DragEvent) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      // React carries events up through portals, so a drop target inside a
      // dialog would otherwise hand the same files to the page behind it.
      event.stopPropagation();
      depth.current = 0;
      setDragging(false);
      const take = (dropped: DroppedFile[]) => {
        const files = accept ? dropped.filter(({ file }) => matchesAccept(file, accept)) : dropped;
        if (files.length > 0) onFiles(files);
        else if (dropped.length > 0) host.toast.error(t("fileDrop.unsupported"));
      };
      // A folder is readable only as an entry, and only while the drop is
      // under way, so the entries are taken now and walked after.
      const entries = Array.from(event.dataTransfer.items ?? [], (item) =>
        item.kind === "file" ? item.webkitGetAsEntry() : null
      );
      if (entries.some((entry) => entry?.isDirectory)) {
        void Promise.all(entries.map((entry) => (entry ? walk(entry, []) : [])))
          .then((found) => take(found.flat()))
          .catch(() => host.toast.error(t("fileDrop.unreadable")));
      } else {
        take(Array.from(event.dataTransfer.files, (file) => ({ file, folders: [] })));
      }
    },
  };

  return { dragging: enabled && dragging, handlers };
};
