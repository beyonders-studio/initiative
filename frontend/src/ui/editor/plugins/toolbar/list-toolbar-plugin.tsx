import { Button } from "@/ui/button";
import {
  LIST_TYPES,
  useBlockFormatActions,
  useIndentActions,
} from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { Toggle } from "@/ui/toggle";

/** Bulleted, numbered and check lists, then indenting where there is no menu
 *  for it, as a word processor lays them out. A list's button pressed again
 *  turns it back into text. */
export function ListToolbarPlugin({ indent }: { indent: boolean }) {
  const lists = useBlockFormatActions(LIST_TYPES);
  const indents = useIndentActions();

  return (
    <div className="flex items-center gap-1">
      {lists.map((action) => (
        <Toggle
          key={action.id}
          size="sm"
          pressed={action.active}
          aria-label={action.label}
          title={action.title ?? action.label}
          onClick={action.run}
        >
          {action.icon}
        </Toggle>
      ))}
      {indent &&
        indents.map((action) => (
          <Button
            key={action.id}
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label={action.label}
            title={action.label}
            onClick={action.run}
          >
            {action.icon}
          </Button>
        ))}
    </div>
  );
}
