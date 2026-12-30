import type { PointerEvent } from "react";

import {
  $getPageSetup,
  $setGuides,
  type PageGuide,
} from "@/ui/editor/extensions/page-setup-extension";
import type { HeaderFooterEditing } from "@/ui/editor/header-footer";
import { showMarks } from "@/ui/editor/page-grid";
import type { PageView } from "@/ui/editor/page-view";

/** Pull a guide out of a ruler, or, with `moved`, one already on a page:
 *  let go on a page it stays there, and let go off them it is gone. One on a
 *  page the document no longer has goes too. */
export function pullGuide(
  down: PointerEvent<HTMLElement>,
  orient: PageGuide["orient"],
  sheet: HTMLElement | null,
  { size, show }: PageView,
  { onPages }: HeaderFooterEditing,
  moved?: PageGuide
) {
  if (down.button !== 0 || !sheet) return;
  down.preventDefault();
  const pages = () =>
    [...sheet.querySelectorAll("[data-page-sheet]")].map((page) => page.getBoundingClientRect());
  const { currentTarget: held } = down;
  const found = ({ clientX: x, clientY: y }: globalThis.PointerEvent) => {
    const all = pages();
    const page = all.findIndex(
      (at) => x >= at.left && x <= at.right && y >= at.top && y <= at.bottom
    );
    return { page, at: all[page], count: all.length };
  };
  const onMove = (move: globalThis.PointerEvent) => {
    if (moved) held.style.opacity = "0";
    const { at } = found(move);
    showMarks(
      !at
        ? []
        : orient === "horz"
          ? [{ left: at.left, top: move.clientY, width: at.width, height: 0 }]
          : [{ left: move.clientX, top: at.top, width: 0, height: at.height }]
    );
  };
  const end = () => {
    document.removeEventListener("pointermove", onMove);
    document.removeEventListener("pointerup", onUp);
    document.removeEventListener("pointercancel", end);
    held.style.opacity = "";
    showMarks([]);
  };
  const onUp = (up: globalThis.PointerEvent) => {
    end();
    const pressed = Math.hypot(up.clientX - down.clientX, up.clientY - down.clientY);
    if (pressed < 4) return;
    const { page, at, count } = found(up);
    if (!at && !moved) return;
    const px = at && (orient === "horz" ? up.clientY - at.top : up.clientX - at.left);
    onPages(() => {
      // Read now: somebody else may have changed them since the press.
      const kept = $getPageSetup().guides.filter(
        ({ orient: way, pos, page: on }) =>
          on < count && !(way === moved?.orient && pos === moved.pos && on === moved.page)
      );
      $setGuides(
        at ? [...kept, { orient, pos: Math.round((px * size.w) / at.width), page }] : kept
      );
    });
    if (at) show({ guides: true });
  };
  document.addEventListener("pointermove", onMove);
  document.addEventListener("pointerup", onUp);
  document.addEventListener("pointercancel", end);
}
