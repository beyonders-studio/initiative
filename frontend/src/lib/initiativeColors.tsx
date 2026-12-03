import { colorCss } from "../ui/lib/colors";
import { cn } from "../ui/lib/utils";

/** The colour a new initiative, calendar or tag starts on, and a wiki's accent
 *  until it has one: the server's own default. */
export const DEFAULT_COLOR = "#6366F1";

/** The CSS an initiative's color draws with: the app's accent when it has none. */
export const resolveInitiativeColor = (color?: string | null): string =>
  colorCss(color) ?? "var(--primary)";

export const InitiativeColorDot = ({
  color,
  className,
}: {
  color?: string | null;
  className?: string;
}) => (
  <span
    className={cn("inline-block h-2.5 w-2.5 rounded-full", className)}
    style={{ backgroundColor: resolveInitiativeColor(color) }}
    aria-hidden="true"
  />
);
