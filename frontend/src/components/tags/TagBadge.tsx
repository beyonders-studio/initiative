import { Link, useNavigate } from "@tanstack/react-router";
import { X } from "lucide-react";
import { memo, type ReactElement, useState } from "react";
import { useTranslation } from "react-i18next";

import type { TagSummary } from "@/api/generated/initiativeAPI.schemas";
import { tagLabel } from "@/lib/tags";
import { ContextMenu, ContextMenuTrigger } from "@/ui/context-menu";
import type { FieldRendererProps } from "@/ui/layouts/fields";
import { colorCss, colorInk } from "@/ui/lib/colors";
import { cn } from "@/ui/lib/utils";

import { TagContextMenu } from "./TagMenu";

interface TagBadgeProps {
  tag: TagSummary;
  to?: string;
  /** Set when the badge renders inside a wrapping link (card-as-anchor):
   * navigates programmatically instead of nesting an `<a>` in an `<a>`,
   * and stops the click from also triggering the outer link. */
  nested?: boolean;
  onClick?: () => void;
  onRemove?: () => void;
  size?: "sm" | "md";
  className?: string;
}

export function TagBadge({
  tag,
  to,
  nested = false,
  onClick,
  onRemove,
  size = "sm",
  className,
}: TagBadgeProps) {
  const { t } = useTranslation("tags");
  const navigate = useNavigate();
  const label = tagLabel(tag);
  const handleClick = onClick ?? (to && nested ? () => void navigate({ to }) : undefined);
  const isClickable = !!handleClick || !!to;
  // A chip that opens its tag has the tag's menu, mounted once first opened.
  const [menuOpened, setMenuOpened] = useState(false);

  // No character cap: the badge is `max-w-full` and its label is `truncate`,
  // so the browser cuts the name exactly where the room runs out and nowhere
  // earlier. A cap measured in characters can only ever be wrong — it cut
  // "Documentation" down in a column with space for three times that, and
  // 12 characters of a proportional font is a different width per tag anyway.
  // The full name is on `title` either way.

  const sharedClassName = cn(
    "inline-flex min-w-0 max-w-full items-center gap-1 rounded-md font-medium",
    size === "sm" && "px-1.5 py-0.5 text-xs",
    size === "md" && "px-2 py-1 text-sm",
    isClickable && "cursor-pointer hover:opacity-80",
    !tag.color && "bg-muted text-muted-foreground",
    className
  );

  // A tag with no color is a muted badge.
  const sharedStyle = tag.color
    ? { backgroundColor: colorCss(tag.color), color: colorInk(tag.color) }
    : undefined;

  const removeButton = onRemove ? (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        e.preventDefault();
        onRemove();
      }}
      className="ml-0.5 shrink-0 rounded-sm hover:opacity-70 focus:outline-none"
      aria-label={t("badge.remove", { name: tag.name })}
    >
      <X className={cn(size === "sm" ? "h-3 w-3" : "h-4 w-4")} />
    </button>
  ) : null;

  let chip: ReactElement;
  if (to && !nested) {
    // When onRemove is also set, wrap in a span so the button isn't nested inside the link
    chip = removeButton ? (
      <span className={sharedClassName} style={sharedStyle} title={label}>
        <Link to={to} className="truncate hover:underline">
          {label}
        </Link>
        {removeButton}
      </span>
    ) : (
      <Link to={to} className={sharedClassName} style={sharedStyle} title={label}>
        <span className="truncate">{label}</span>
      </Link>
    );
  } else {
    chip = (
      // biome-ignore lint/a11y/noStaticElementInteractions: Only add onClick if it's interactive, and handle keyboard events for accessibility
      <span
        role={isClickable ? "button" : undefined}
        tabIndex={isClickable ? 0 : undefined}
        onClick={
          handleClick
            ? (e) => {
                e.preventDefault();
                e.stopPropagation();
                handleClick();
              }
            : undefined
        }
        onKeyDown={
          handleClick
            ? (e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  e.stopPropagation();
                  handleClick();
                }
              }
            : undefined
        }
        className={sharedClassName}
        style={sharedStyle}
        title={label}
      >
        <span className="truncate">{label}</span>
        {removeButton}
      </span>
    );
  }

  if (!to) return chip;
  return (
    <ContextMenu onOpenChange={(open) => open && setMenuOpened(true)}>
      <ContextMenuTrigger asChild>{chip}</ContextMenuTrigger>
      {menuOpened ? <TagContextMenu tag={tag} to={to} /> : null}
    </ContextMenu>
  );
}

interface TagBadgeListProps {
  tags: TagSummary[];
  /** How many badges show before the rest collapse into "+N". */
  limit?: number;
  /** Where each badge links; omitted, the badges are plain. */
  tagHref?: (tag: TagSummary) => string;
  nested?: boolean;
  className?: string;
}

/** The first few of a row's tags as badges, and a count of the rest. */
export function TagBadgeList({ tags, limit = 3, tagHref, nested, className }: TagBadgeListProps) {
  const { t } = useTranslation("tags");
  if (tags.length === 0) return null;
  const hidden = tags.slice(limit);
  return (
    <div className={cn("flex flex-wrap gap-1", className)}>
      {tags.slice(0, limit).map((tag) => (
        <TagBadge key={tag.id} tag={tag} size="sm" to={tagHref?.(tag)} nested={nested} />
      ))}
      {hidden.length > 0 && (
        <span className="text-muted-foreground text-xs" title={hidden.map(tagLabel).join(", ")}>
          {t("badge.more", { count: hidden.length })}
        </span>
      )}
    </div>
  );
}

/** An item's tags as a layout draws its `tags` field: each as a badge on a
 *  card, the first few in a table's cell. Each opens the tag's own page. */
export const TagsFieldBadges = memo(function TagsFieldBadges({
  value,
  item,
  variant,
  env,
}: FieldRendererProps) {
  const tags = value as TagSummary[];
  const tagHref = (tag: TagSummary) => env.communityPath(`/tags/${tag.id}`, item);
  if (variant === "cell") {
    return tags.length > 0 ? (
      <TagBadgeList tags={tags} tagHref={tagHref} />
    ) : (
      <span className="text-muted-foreground text-sm">&mdash;</span>
    );
  }
  return tags.map((tag) => <TagBadge key={tag.id} tag={tag} size="sm" to={tagHref(tag)} />);
});
