import { act, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useMoveTransition } from "./useMoveTransition";

const places = (order: readonly string[]) =>
  new Map(order.map((key, index) => [key, String(index)]));

const List = ({ order, enabled }: { order: readonly string[]; enabled: boolean }) => {
  const shown = useMoveTransition(order, places, enabled);
  return (
    <ul>
      {shown.map((key) => (
        <li key={key} data-move-key={key}>
          {key}
        </li>
      ))}
    </ul>
  );
};

const drawn = (container: HTMLElement) =>
  [...container.querySelectorAll("li")].map(
    (item) =>
      `${item.textContent}${item.style.viewTransitionName ? `=${item.style.viewTransitionName}` : ""}`
  );

describe("useMoveTransition", () => {
  afterEach(() => {
    Reflect.deleteProperty(document, "startViewTransition");
  });

  it("slides what moved, and leaves a drag's own drop to the drag", async () => {
    const before: string[][] = [];
    const start = vi.fn((update: () => void) => {
      before.push(drawn(document.body));
      const finished = Promise.resolve().then(update);
      return { ready: Promise.resolve(), finished, updateCallbackDone: finished };
    });
    Object.assign(document, { startViewTransition: start });

    const { container, rerender } = render(<List order={["a", "b", "c"]} enabled />);
    rerender(<List order={["b", "a", "c"]} enabled />);
    await act(async () => {});
    expect(start).toHaveBeenCalledTimes(1);
    // Named as they stood: the two that swapped, and not the one that stayed.
    expect(before[0]).toEqual(["a=move-1", "b=move-0", "c"]);
    expect(drawn(container)).toEqual(["b", "a", "c"]);

    // A drag, and its drop landing as the drag ends.
    rerender(<List order={["b", "a", "c"]} enabled={false} />);
    rerender(<List order={["c", "b", "a"]} enabled />);
    await act(async () => {});
    expect(start).toHaveBeenCalledTimes(1);
    expect(drawn(container)).toEqual(["c", "b", "a"]);
  });
});
