import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";

/** Whether `element` shows whole, inside every box that clips it. A moving
 *  element is drawn above the page, where nothing clips it, so one scrolled
 *  out of sight would appear from nowhere. */
const inView = (element: Element) => {
  const rect = element.getBoundingClientRect();
  if (rect.top < 0 || rect.left < 0 || rect.bottom > innerHeight || rect.right > innerWidth) {
    return false;
  }
  for (let box = element.parentElement; box; box = box.parentElement) {
    const { overflowX, overflowY } = getComputedStyle(box);
    if (overflowX === "visible" && overflowY === "visible") continue;
    const clip = box.getBoundingClientRect();
    if (
      rect.top < clip.top ||
      rect.left < clip.left ||
      rect.bottom > clip.bottom ||
      rect.right > clip.right
    ) {
      return false;
    }
  }
  return true;
};

/** Give the element each of `keys` names the name it moves by, or none. A
 *  key drawn twice moves neither: a name has to be the page's only one. */
const name = (keys: readonly string[], on: boolean) => {
  const index = new Map(keys.map((key, at) => [key, at]));
  const found = new Map<string, HTMLElement[]>();
  for (const element of document.querySelectorAll<HTMLElement>("[data-move-key]")) {
    const key = element.dataset.moveKey ?? "";
    if (index.has(key)) found.set(key, [...(found.get(key) ?? []), element]);
  }
  for (const [key, elements] of found) {
    for (const element of elements) {
      element.style.viewTransitionName =
        on && elements.length === 1 && inView(element) ? `move-${index.get(key)}` : "";
    }
  }
};

/**
 * `value` as it is drawn. A change that moves what was already on screen is
 * drawn as each thing sliding from where it was to where it is, so a card
 * that changes column, or a page somebody else files elsewhere, is seen to go
 * rather than vanishing from one place and appearing in another.
 *
 * `placesOf` says where each thing is in a value, by its key: what an element
 * carrying `data-move-key` with that key draws. Whatever is in a different
 * place after the change moves; nothing else does.
 *
 * Only for moves people don't make themselves: nothing moves while `enabled`
 * is false, nor in the change that turns it back on, so a drag's own drop is
 * left to the drag. Nor under reduced motion, nor where the browser can't.
 */
export const useMoveTransition = <T>(
  value: T,
  placesOf: (value: T) => ReadonlyMap<string, string>,
  enabled = true
): T => {
  const [shown, setShown] = useState(value);
  const steady = useRef(enabled);
  useEffect(() => {
    const animate = enabled && steady.current;
    steady.current = enabled;
    if (Object.is(shown, value)) return;
    if (
      !animate ||
      typeof document.startViewTransition !== "function" ||
      matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      setShown(value);
      return;
    }
    const before = placesOf(shown);
    const keys = [...placesOf(value)]
      .filter(([key, place]) => before.has(key) && before.get(key) !== place)
      .map(([key]) => key);
    if (keys.length === 0) {
      setShown(value);
      return;
    }
    const root = document.documentElement;
    name(keys, true);
    root.dataset.moving = "";
    const transition = document.startViewTransition(() => {
      flushSync(() => setShown(value));
      name(keys, true);
    });
    const done = () => {
      name(keys, false);
      delete root.dataset.moving;
    };
    // Passed over for a newer change, it is still drawn, without the slide.
    transition.ready.catch(() => undefined);
    transition.finished.then(done, done);
  }, [shown, value, enabled, placesOf]);
  return shown;
};
