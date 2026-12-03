/** How tall a dashboard's grid rows are, and the gap between widgets, across
 *  and down. A widget placed anywhere else is as tall as it is on a
 *  dashboard. */
export const WIDGET_ROW_HEIGHT = 56;
export const WIDGET_GAP = 16;

/** How tall a widget `rows` grid rows high is, in pixels: its catalog
 *  default where it has no grid place of its own. */
export const widgetHeight = (rows = 4): number =>
  rows * WIDGET_ROW_HEIGHT + (rows - 1) * WIDGET_GAP;
