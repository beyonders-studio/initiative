import * as SheetPrimitive from "@radix-ui/react-dialog";
import { cva, type VariantProps } from "class-variance-authority";
import { X } from "lucide-react";
import * as React from "react";
import { useTranslation } from "react-i18next";

import { dialogOverlayClassName, dialogSurfaceClassName } from "@/ui/dialog";
import { FieldContext } from "@/ui/field";
import { usePortalContainer } from "@/ui/lib/portalContainer";
import { cn } from "@/ui/lib/utils";

// Radix draws a dialog's overlay only when it is modal, so the content can sit
// inside the overlay only then. The root says which it is.
const SheetModalContext = React.createContext(true);

const Sheet = ({ modal = true, ...props }: React.ComponentProps<typeof SheetPrimitive.Root>) => (
  <SheetModalContext.Provider value={modal}>
    <SheetPrimitive.Root modal={modal} {...props} />
  </SheetModalContext.Provider>
);

const SheetPortal = SheetPrimitive.Portal;

const SheetTrigger = SheetPrimitive.Trigger;

const SheetOverlay = React.forwardRef<
  React.ElementRef<typeof SheetPrimitive.Overlay>,
  React.ComponentPropsWithoutRef<typeof SheetPrimitive.Overlay>
>(({ className, ...props }, ref) => (
  <SheetPrimitive.Overlay
    data-slot="sheet-overlay"
    className={cn(
      // The overlay fades for as long as the sheet slides, so it never goes
      // before the sheet drawn inside it has finished leaving.
      dialogOverlayClassName,
      "data-[state=closed]:duration-300 data-[state=open]:duration-500",
      className
    )}
    {...props}
    ref={ref}
  />
));
SheetOverlay.displayName = SheetPrimitive.Overlay.displayName;

const sheetVariants = cva(
  `${dialogSurfaceClassName} fixed transition ease-in-out data-[state=closed]:duration-300 data-[state=open]:duration-500`,
  {
    variants: {
      side: {
        top: "data-[state=closed]:slide-out-to-top data-[state=open]:slide-in-from-top inset-x-0 border-b",
        bottom:
          "data-[state=closed]:slide-out-to-bottom data-[state=open]:slide-in-from-bottom inset-x-0 bottom-0 border-t",
        left: "data-[state=closed]:slide-out-to-left data-[state=open]:slide-in-from-left bottom-0 left-0 w-3/4 border-r sm:max-w-sm",
        right:
          "data-[state=closed]:slide-out-to-right data-[state=open]:slide-in-from-right right-0 bottom-0 w-3/4 border-l sm:max-w-sm",
      },
      // A modal sheet is placed in its overlay, which already starts below a
      // title bar the page draws; a non-modal one is placed in the window, so
      // it starts below the bar itself rather than under the window's buttons.
      modal: {
        true: "",
        false: "",
      },
    },
    compoundVariants: [
      { side: ["top", "left", "right"], modal: true, className: "top-0" },
      { side: ["top", "left", "right"], modal: false, className: "top-app" },
    ],
    defaultVariants: {
      side: "right",
      modal: true,
    },
  }
);

interface SheetContentProps
  extends React.ComponentPropsWithoutRef<typeof SheetPrimitive.Content>,
    Omit<VariantProps<typeof sheetVariants>, "modal"> {
  /** Where the sheet is drawn; the kit's portal container when not given. */
  container?: HTMLElement | null;
}

const SheetContent = React.forwardRef<
  React.ElementRef<typeof SheetPrimitive.Content>,
  SheetContentProps
>(({ side = "right", container, className, children, ...props }, ref) => {
  const { t } = useTranslation("ui");
  const modal = React.useContext(SheetModalContext);
  const fallback = usePortalContainer();
  const content = (
    <SheetPrimitive.Content
      ref={ref}
      className={cn(sheetVariants({ side, modal }), className)}
      {...props}
    >
      <SheetPrimitive.Close
        className="absolute right-4 rounded-sm opacity-70 ring-offset-background transition-opacity hover:opacity-100 focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 disabled:pointer-events-none data-[state=open]:bg-secondary"
        style={
          side === "left" || side === "right"
            ? { top: "calc(var(--safe-area-inset-top) + 1rem)" }
            : { top: "1rem" }
        }
      >
        <X className="h-4 w-4" />
        <span className="sr-only">{t("close")}</span>
      </SheetPrimitive.Close>
      {/* A sheet's fields are its own, not those of a field it opened from. */}
      <FieldContext value={null}>{children}</FieldContext>
    </SheetPrimitive.Content>
  );
  return (
    <SheetPortal container={container ?? fallback}>
      {/* Inside its overlay, so it always paints above it (see DialogContent).
          A non-modal sheet has no overlay, and draws its own backdrop if any. */}
      {modal ? <SheetOverlay>{content}</SheetOverlay> : content}
    </SheetPortal>
  );
});
SheetContent.displayName = SheetPrimitive.Content.displayName;

const SheetHeader = ({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn("flex flex-col space-y-2 text-center sm:text-left", className)} {...props} />
);
SheetHeader.displayName = "SheetHeader";

const SheetTitle = React.forwardRef<
  React.ElementRef<typeof SheetPrimitive.Title>,
  React.ComponentPropsWithoutRef<typeof SheetPrimitive.Title>
>(({ className, ...props }, ref) => (
  <SheetPrimitive.Title
    ref={ref}
    className={cn("font-semibold text-foreground text-lg", className)}
    {...props}
  />
));
SheetTitle.displayName = SheetPrimitive.Title.displayName;

const SheetDescription = React.forwardRef<
  React.ElementRef<typeof SheetPrimitive.Description>,
  React.ComponentPropsWithoutRef<typeof SheetPrimitive.Description>
>(({ className, ...props }, ref) => (
  <SheetPrimitive.Description
    ref={ref}
    className={cn("text-muted-foreground text-sm", className)}
    {...props}
  />
));
SheetDescription.displayName = SheetPrimitive.Description.displayName;

export {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetOverlay,
  SheetPortal,
  SheetTitle,
  SheetTrigger,
};
