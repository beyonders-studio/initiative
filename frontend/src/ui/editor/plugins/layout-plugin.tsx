import { createCommand, type LexicalCommand, type NodeKey } from "lexical";
import { Columns2Icon, Columns3Icon, Columns4Icon } from "lucide-react";

/** The columns offered, each with its widths as a grid template. */
export const COLUMN_LAYOUTS = [
  { label: "columnLayouts.twoEqual", Icon: Columns2Icon, template: "1fr 1fr" },
  { label: "columnLayouts.twoQuarterLeft", Icon: Columns2Icon, template: "1fr 3fr" },
  { label: "columnLayouts.threeEqual", Icon: Columns3Icon, template: "1fr 1fr 1fr" },
  { label: "columnLayouts.threeWideMiddle", Icon: Columns3Icon, template: "1fr 2fr 1fr" },
  { label: "columnLayouts.fourEqual", Icon: Columns4Icon, template: "1fr 1fr 1fr 1fr" },
] as const;

export const INSERT_LAYOUT_COMMAND: LexicalCommand<string> = createCommand<string>();

export const UPDATE_LAYOUT_COMMAND: LexicalCommand<{
  template: string;
  nodeKey: NodeKey;
}> = createCommand<{ template: string; nodeKey: NodeKey }>();
