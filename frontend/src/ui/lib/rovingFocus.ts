import { type FocusEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";

const CONTROLS = "button, input";

/** The controls a keyboard moves between: enabled, and not put away. */
const controlsIn = (root: HTMLElement) =>
  Array.from(root.querySelectorAll<HTMLElement>(CONTROLS)).filter(
    (control) => !control.matches(":disabled") && !control.closest("[hidden]")
  );

/** Make `stop` the one control of `container` that Tab reaches. */
const setStop = (container: HTMLElement, stop: HTMLElement | undefined) => {
  for (const control of container.querySelectorAll<HTMLElement>(CONTROLS)) {
    control.tabIndex = control === stop ? 0 : -1;
  }
};

/**
 * One Tab stop for a row or list of controls, with the arrow keys moving
 * between them: Left and Right (Up and Down for a list), wrapping, and Home and
 * End. The stop is the control used last, or the first. A text field keeps the
 * keys that move its caret.
 *
 * Spread `props` on the element holding the controls; `root` is that element.
 */
export const useRovingFocus = <T extends HTMLElement>(
  orientation: "horizontal" | "vertical" = "horizontal"
) => {
  const [root, setRoot] = useState<T | null>(null);
  const last = useRef<HTMLElement | null>(null);

  // Controls come and go (a row sheds them, undo runs out), so the stop is
  // kept on one that can take it.
  useEffect(() => {
    if (!root) return;
    const sync = () => {
      const controls = controlsIn(root);
      setStop(root, last.current && controls.includes(last.current) ? last.current : controls[0]);
    };
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(root, {
      subtree: true,
      childList: true,
      attributeFilter: ["disabled", "hidden"],
    });
    return () => observer.disconnect();
  }, [root]);

  const props = {
    ref: setRoot,
    onFocus: (event: FocusEvent<T>) => {
      const target = event.target;
      if (!event.currentTarget.contains(target) || !target.matches(CONTROLS)) return;
      last.current = target;
      setStop(event.currentTarget, target);
    },
    onKeyDown: (event: KeyboardEvent<T>) => {
      const container = event.currentTarget;
      const target = event.target as HTMLElement;
      // A menu or picker a control opened sends its keys here too, through
      // its portal: those are its own.
      if (event.defaultPrevented || !container.contains(target)) return;
      const [back, forward] =
        orientation === "horizontal" ? ["ArrowLeft", "ArrowRight"] : ["ArrowUp", "ArrowDown"];
      if (![back, forward, "Home", "End"].includes(event.key)) return;
      // A text field keeps the keys that move its caret.
      if (
        target instanceof HTMLInputElement &&
        (orientation === "horizontal" || event.key === "Home" || event.key === "End")
      ) {
        return;
      }

      const controls = controlsIn(container);
      const index = controls.indexOf(target);
      if (index < 0) return;
      const next =
        event.key === "Home"
          ? 0
          : event.key === "End"
            ? controls.length - 1
            : (index + (event.key === forward ? 1 : -1) + controls.length) % controls.length;
      event.preventDefault();
      controls[next].focus();
    },
  };
  return { root, props };
};
