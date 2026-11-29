import { ChevronDown } from "lucide-react";
import { type ReactNode, useState } from "react";

import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/ui/collapsible";
import { cn } from "@/ui/lib/utils";

/** A bordered group of parts. A title lets the reader fold it, and
 *  `collapsed` starts it folded. `aside` sits beside the title, outside what
 *  folds it: a "?" that opens help, say. */
export const Section = ({
  title,
  collapsed = false,
  spacing = "space-y-4",
  aside,
  children,
}: {
  title?: string;
  collapsed?: boolean;
  spacing?: "space-y-2" | "space-y-4";
  aside?: ReactNode;
  children: ReactNode;
}) => {
  const [open, setOpen] = useState(!collapsed);
  return (
    <section
      className={cn("rounded-lg border bg-card p-4 text-card-foreground shadow-sm", spacing)}
    >
      {title ? (
        <Collapsible open={open} onOpenChange={setOpen} className={spacing}>
          <div className="flex items-center gap-1">
            <CollapsibleTrigger className="flex min-w-0 flex-1 items-center justify-between gap-2 font-medium text-sm">
              {title}
              <ChevronDown
                className={cn("h-4 w-4 transition-transform", open && "rotate-180")}
                aria-hidden="true"
              />
            </CollapsibleTrigger>
            {aside}
          </div>
          <CollapsibleContent className={spacing}>{children}</CollapsibleContent>
        </Collapsible>
      ) : (
        children
      )}
    </section>
  );
};
