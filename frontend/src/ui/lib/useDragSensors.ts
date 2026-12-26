import {
  type KeyboardCoordinateGetter,
  KeyboardSensor,
  MouseSensor,
  TouchSensor,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import { sortableKeyboardCoordinates } from "@dnd-kit/sortable";
import { useMemo } from "react";

// A mouse drag starts once the pointer has moved a few pixels, so a click is
// still a click.
const MOUSE = { activationConstraint: { distance: 4 } };
// A touch drag starts after a short press and hold, so a swipe still scrolls.
// Held on still, the item's right-click menu opens too, and gives way to the
// drag once the finger moves (`ContextMenuTrigger`).
const TOUCH = { activationConstraint: { delay: 200, tolerance: 8 } };
const KEYBOARD = { coordinateGetter: sortableKeyboardCoordinates };

interface DragSensorOptions {
  /** Space or Enter picks the item up and the arrow keys move it. Only where
   *  those keys do nothing else on what is dragged. `true` steps between
   *  sortable items; a getter steps through places of the caller's own. Keep a
   *  getter's identity stable: a new one replaces the sensors. */
  keyboard?: boolean | KeyboardCoordinateGetter;
  /** Off where a touch means something else until the person asks to drag. */
  touch?: boolean;
}

/** The sensors every drag in the app starts with, so one drag feels like another. */
export const useDragSensors = ({ keyboard = false, touch = true }: DragSensorOptions = {}) => {
  const mouse = useSensor(MouseSensor, MOUSE);
  const finger = useSensor(TouchSensor, TOUCH);
  const keyOptions = useMemo(
    () => (typeof keyboard === "function" ? { coordinateGetter: keyboard } : KEYBOARD),
    [keyboard]
  );
  const keys = useSensor(KeyboardSensor, keyOptions);
  return useSensors(mouse, touch ? finger : null, keyboard ? keys : null);
};
