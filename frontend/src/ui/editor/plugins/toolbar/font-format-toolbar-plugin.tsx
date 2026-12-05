import { useTextFormatActions } from "@/ui/editor/plugins/toolbar/toolbar-actions";
import { ToggleGroup, ToggleGroupItem } from "@/ui/toggle-group";

export function FontFormatToolbarPlugin() {
  const actions = useTextFormatActions();
  const activeFormats = actions.filter((action) => action.active).map((action) => action.id);

  return (
    // The toolbar moves between its controls with the arrow keys; the group
    // does not keep a stop of its own.
    <ToggleGroup type="multiple" value={activeFormats} size="sm" rovingFocus={false}>
      {actions.map((action) => (
        <ToggleGroupItem
          key={action.id}
          value={action.id}
          aria-label={action.label}
          title={action.title}
          onClick={action.run}
        >
          {action.icon}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  );
}
