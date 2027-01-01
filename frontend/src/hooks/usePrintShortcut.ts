import { IS_APPLE } from "@lexical/utils";
import { useEffect, useEffectEvent } from "react";

/**
 * Ctrl+P, or Cmd+P on a Mac, prints the file rather than the app's page around
 * it. Where there is nothing of ours to print (`null`), the browser keeps it.
 */
export const usePrintShortcut = (print: (() => void) | null) => {
  const active = print !== null;
  const run = useEffectEvent(() => print?.());
  useEffect(() => {
    if (!active) return;
    const handler = (event: KeyboardEvent) => {
      // On a Mac, Ctrl+P moves the cursor up a line.
      const modifier = IS_APPLE ? event.metaKey : event.ctrlKey;
      if (!modifier || event.shiftKey || event.altKey || event.key.toLowerCase() !== "p") return;
      event.preventDefault();
      if (!event.repeat) run();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [active]);
};
