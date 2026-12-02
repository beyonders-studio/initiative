/**
 * The Home widgets popped out of the desktop app into windows of their own:
 * which, whether each is kept on top, and where its window was, kept on this
 * computer so they open again with the app.
 */
import { getItem, setItem } from "@/lib/storage";

export interface HomePopOut {
  view: string;
  id: string;
  pinned?: boolean;
  bounds?: { left: number; top: number; width: number; height: number };
}

const KEY = "home:pop-outs";
const listeners = new Set<() => void>();
let current: HomePopOut[] | null = null;

const read = (): HomePopOut[] => {
  try {
    const raw: unknown = JSON.parse(getItem(KEY) ?? "[]");
    return Array.isArray(raw)
      ? raw.filter(
          (entry): entry is HomePopOut =>
            typeof entry?.view === "string" && typeof entry?.id === "string"
        )
      : [];
  } catch {
    return [];
  }
};

const write = (next: HomePopOut[]) => {
  current = next;
  setItem(KEY, JSON.stringify(next));
  for (const listener of listeners) listener();
};

const isEntry = (view: string, id: string) => (entry: HomePopOut) =>
  entry.view === view && entry.id === id;

export const homePopOuts = (): HomePopOut[] => {
  current ??= read();
  return current;
};

export const subscribeHomePopOuts = (listener: () => void): (() => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

/** The name its window goes by, which the desktop app knows a pop-out by. */
export const popOutName = ({ view, id }: HomePopOut): string => `home-widget:${view}:${id}`;

export const popOut = (view: string, id: string): void => {
  if (!homePopOuts().some(isEntry(view, id))) write([...homePopOuts(), { view, id }]);
};

export const updatePopOut = (view: string, id: string, patch: Partial<HomePopOut>): void =>
  write(homePopOuts().map((entry) => (isEntry(view, id)(entry) ? { ...entry, ...patch } : entry)));

export const closePopOut = (view: string, id: string): void =>
  write(homePopOuts().filter((entry) => !isEntry(view, id)(entry)));
