import { ChevronDownIcon } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/ui/button";
import { Input } from "@/ui/input";
import { useRovingFocus } from "@/ui/lib/rovingFocus";
import { cn } from "@/ui/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/ui/popover";

/** The sizes the list offers; the field at its end takes any other. */
export const FONT_SIZES = [8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 36, 48, 72];

/**
 * A font size, picked from a list of the usual ones or typed at its end, in
 * pixels. The caller keeps the size within what its surface accepts.
 */
export const FontSizePicker = ({
  value,
  onChange,
  disabled,
  bordered = false,
}: {
  value: number;
  onChange: (size: number) => void;
  disabled?: boolean;
  /** Drawn as a box, beside a ribbon's font box. */
  bordered?: boolean;
}) => {
  const { t } = useTranslation("ui");
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const list = useRovingFocus<HTMLDivElement>("vertical");

  const choose = (size: number) => {
    onChange(size);
    setOpen(false);
  };

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        setTyped("");
      }}
    >
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant={bordered ? "outline" : "ghost"}
          size="sm"
          disabled={disabled}
          className={cn(
            "h-8 w-14 justify-between gap-1 px-2 tabular-nums",
            bordered && "font-normal shadow-none"
          )}
          aria-label={t("fontSize.label")}
          title={t("fontSize.label")}
        >
          {value}
          <ChevronDownIcon className="size-3 text-muted-foreground" aria-hidden />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className="w-28 p-1"
        // Open on the size in use, as a list of choices does.
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          const content = event.currentTarget as HTMLElement;
          const sizes = content.querySelectorAll<HTMLElement>("button");
          (content.querySelector<HTMLElement>('[aria-pressed="true"]') ?? sizes[0])?.focus();
        }}
      >
        <div
          role="group"
          aria-label={t("fontSize.label")}
          className="flex flex-col gap-1"
          {...list.props}
        >
          <div className="flex max-h-64 flex-col overflow-y-auto">
            {FONT_SIZES.map((size) => (
              <button
                key={size}
                type="button"
                aria-pressed={size === value}
                onClick={() => choose(size)}
                className={cn(
                  "rounded-sm px-2 py-1 text-left text-sm tabular-nums outline-none hover:bg-accent focus-visible:bg-accent",
                  size === value && "font-semibold"
                )}
              >
                {size}
              </button>
            ))}
          </div>
          <Input
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            onKeyDown={(event) => {
              if (event.key !== "Enter") return;
              event.preventDefault();
              const size = Number(typed);
              if (Number.isInteger(size) && size > 0) choose(size);
            }}
            inputMode="numeric"
            placeholder={t("fontSize.other")}
            aria-label={t("fontSize.other")}
            className="h-8"
          />
        </div>
      </PopoverContent>
    </Popover>
  );
};
