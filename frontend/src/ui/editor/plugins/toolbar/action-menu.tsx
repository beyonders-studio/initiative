import { Fragment, type ReactNode } from "react";

import {
  DropdownMenuCheckboxItem,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from "@/ui/dropdown-menu";
import type { EditorAction } from "@/ui/editor/plugins/toolbar/toolbar-actions";

/** An action as a menu entry, or the submenu it opens. */
export const entry = (action: EditorAction): ReactNode => {
  const opens = action.choices?.map(entry) ?? action.submenu;
  return opens ? (
    <DropdownMenuSub key={action.id}>
      <DropdownMenuSubTrigger>
        {action.icon}
        {action.label}
      </DropdownMenuSubTrigger>
      <DropdownMenuSubContent className="min-w-48">{opens}</DropdownMenuSubContent>
    </DropdownMenuSub>
  ) : (
    <DropdownMenuItem key={action.id} onSelect={action.run}>
      {action.icon}
      {action.label}
      {action.shortcut ? <DropdownMenuShortcut>{action.shortcut}</DropdownMenuShortcut> : null}
    </DropdownMenuItem>
  );
};

/** A format the selection has or not, ticked while it has it. */
const check = (action: EditorAction) => (
  <DropdownMenuCheckboxItem
    key={action.id}
    checked={Boolean(action.active)}
    onCheckedChange={() => action.run()}
  >
    {action.icon}
    {action.label}
  </DropdownMenuCheckboxItem>
);

/** Groups of actions with a line between them, one the selection has or not
 *  ticked while it has it. */
export const actionGroups = (groups: EditorAction[][]) =>
  groups.map((group, index) => (
    <Fragment key={group[0]?.id}>
      {index > 0 ? <DropdownMenuSeparator /> : null}
      {group.map((action) => (action.active === undefined ? entry(action) : check(action)))}
    </Fragment>
  ));
