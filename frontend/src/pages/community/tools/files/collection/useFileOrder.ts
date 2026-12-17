import { hashKey } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import {
  type CollectionFilesParams,
  type FileMove,
  useMoveCollectionFile,
  withMove,
} from "@/hooks/useCollections";
import { useMoveTransition } from "@/ui/lib/useMoveTransition";

const places = (files: readonly { id: number }[]) =>
  new Map(files.map((file, index) => [String(file.id), String(index)]));

/**
 * A collection's files in the order they are drawn, and the moves that change
 * it. A file dropped is where it was put from the moment it is let go until
 * the move is answered, and one somebody else moves slides to its new place.
 */
export const useFileOrder = <T extends { id: number }>(
  collectionId: number,
  params: CollectionFilesParams,
  files: T[]
) => {
  const save = useMoveCollectionFile(collectionId, params);
  const [dragging, setDragging] = useState(false);
  // Only in the list it was dropped in: another sort or filter has its own order.
  const list = hashKey([collectionId, params]);
  const [held, setHeld] = useState<{ move: FileMove; list: string } | null>(null);
  const dropped = held?.list === list ? held.move : null;
  const shown = useMoveTransition(files, places, !dragging && dropped === null);
  return {
    files: useMemo(() => (dropped ? withMove(shown, dropped) : shown), [shown, dropped]),
    onDragging: setDragging,
    move: (move: FileMove) => {
      setHeld({ move, list });
      // A failed move is reported where it is written, and the list goes back.
      save
        .mutateAsync(move)
        .catch(() => undefined)
        .finally(() => setHeld((current) => (current?.move === move ? null : current)));
    },
  };
};
