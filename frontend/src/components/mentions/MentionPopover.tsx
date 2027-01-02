import type { TFunction } from "i18next";
import { Plus } from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type { SearchSuggestion, UserSummary } from "@/api/generated/initiativeAPI.schemas";
import { StatusLine } from "@/components/user/ProfileStatus";
import { useInitiative } from "@/hooks/useInitiatives";
import { type ReferenceKinds, useReferenceKinds } from "@/hooks/useReferenceKinds";
import { useCommunityPickerSuggestions } from "@/hooks/useSearch";
import { type MemberSearchScope, useMemberSearch } from "@/hooks/useUsers";
import { folderPathText } from "@/lib/folders";
import { getInitials } from "@/lib/initials";
import type { ActiveMention } from "@/lib/mentions";
import { linkableToolTypes } from "@/lib/references";
import { getAvatarSrc, getUserDisplayName, getUserHandle } from "@/lib/userDisplay";
import { Avatar, AvatarFallback, AvatarImage } from "@/ui/avatar";
import { useDebouncedValue } from "@/ui/lib/useDebouncedValue";
import { cn } from "@/ui/lib/utils";
import { ListSkeleton, SkeletonRegion } from "@/ui/page-skeletons";

/** How many rows a mention picker offers. */
const MENTION_LIMIT = 8;

/** What choosing a row means: a person, or one of the things in this community. */
export type MentionChoice =
  | { user: true; id: number; label: string; member: UserSummary }
  | { user: false; suggestion: SearchSuggestion }
  /** Nothing matched and `[[ ]]` offered to make it. */
  | { user: false; create: string };

/** Where the list is, in pixels from the edges of what holds it. */
export type MentionAnchor = { left: number } & ({ top: number } | { bottom: number });

interface MentionPopoverProps {
  /** The mention being typed — who or what, and how much of it. */
  active: ActiveMention;
  initiativeId: number;
  /** The thing being written in or about, as a reference (`file:12`). Never
   *  offered: a thing does not point at itself. */
  subject?: string | null;
  /** Who `@` offers: the initiative's members unless this says otherwise. */
  members?: MemberSearchScope;
  /** Where the word being typed is. Below the whole field when absent. */
  anchor?: MentionAnchor | null;
  /** What is being written in, which keeps the focus: it is told which row is
   *  the current one, for a screen reader to say. */
  field?: HTMLElement | null;
  onSelect: (choice: MentionChoice) => void;
  onClose: () => void;
  /** Told when it gets out of the way of what is typed, leaving the keys to
   *  the field, and when it is back. */
  onAway?: (away: boolean) => void;
}

/** One offered row, reduced to what the list renders. */
interface Row {
  key: string;
  label: string;
  subtitle: string | null;
  leading: React.ReactNode;
  choose: MentionChoice;
  /** A person's status, beside their name. */
  status?: UserSummary["custom_status"];
}

const memberRow = (member: UserSummary): Row => {
  const src = getAvatarSrc(member);
  const label = getUserDisplayName(member);
  const handle = getUserHandle(member);
  return {
    key: `user-${member.id}`,
    label,
    // The handle under the name is what tells two people of the same name
    // apart. Nothing to add when the line above already IS the handle.
    subtitle: handle === label ? null : handle,
    leading: (
      <Avatar className="h-5 w-5 shrink-0 text-3xs">
        {src ? <AvatarImage src={src} alt={label} /> : null}
        <AvatarFallback userId={member.id}>{getInitials(label)}</AvatarFallback>
      </Avatar>
    ),
    choose: { user: true, id: member.id, label, member },
    status: member.custom_status,
  };
};

const createRow = (name: string, t: TFunction<["comments", "common"]>): Row => ({
  key: `create-${name}`,
  label: t("createNamed", { name }),
  subtitle: null,
  leading: <Plus className="h-4 w-4 shrink-0" />,
  choose: { user: false, create: name },
});

const suggestionRow = (suggestion: SearchSuggestion, kinds: ReferenceKinds): Row => {
  const Icon = kinds.icon(suggestion.entity_type);
  return {
    key: `${suggestion.entity_type}-${suggestion.entity_id}`,
    label: suggestion.title,
    subtitle: suggestion.folder_path ? folderPathText(suggestion.folder_path) : null,
    leading: <Icon className="h-4 w-4 shrink-0" />,
    choose: { user: false, suggestion },
  };
};

/**
 * The list under a half-typed `@` or `#`.
 *
 * People come from the initiative's roster and everything else from the search
 * index — the same two reads the results page makes, for the same reason: a
 * person exists across communities, content exists in one.
 */
export const MentionPopover = ({
  active,
  initiativeId,
  subject,
  members: memberScope,
  anchor,
  field,
  onSelect,
  onClose,
  onAway,
}: MentionPopoverProps) => {
  const { t } = useTranslation(["comments", "common"]);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const popoverRef = useRef<HTMLDivElement>(null);

  const positionClass = anchor ? "" : "top-full left-0 mt-1";
  const positionStyle = anchor ?? undefined;
  const listId = useId();
  // Asked once the typing pauses; until then the list answers earlier words.
  const query = useDebouncedValue(active.query);

  // A community-level surface — a community calendar, say — belongs to no
  // initiative, so there is nothing initiative-scoped to offer.
  const inInitiative = initiativeId > 0;
  const members = useMemberSearch(memberScope ?? { type: "initiative", initiativeId }, {
    search: query,
    pageSize: MENTION_LIMIT,
    enabled: active.user && (memberScope !== undefined || inInitiative),
  });
  // `[[ ]]` reaches the tools this initiative has; `#` reaches everything, and
  // so does `![[ ]]`, as a task is what most want shown in full.
  // Held across renders, so the rows below are rebuilt only when what they
  // come from changes, and moving through them doesn't start them over.
  const { data: initiative } = useInitiative(inInitiative ? initiativeId : null);
  const kinds = useReferenceKinds();
  const types = useMemo(
    (): string[] =>
      active.canCreate && !active.embed
        ? linkableToolTypes(initiative)
        : (active.types ?? kinds.mentionable),
    [active.canCreate, active.embed, active.types, initiative, kinds.mentionable]
  );
  // A bare trigger names nothing yet, so the list opens on what was most
  // recently worked on instead of on nothing at all.
  const suggestions = useCommunityPickerSuggestions(query, {
    types,
    initiative_id: initiativeId,
    // A mention points at work, not at the blueprint work is started from.
    is_template: false,
    subject,
    limit: MENTION_LIMIT,
    enabled: !active.user && inInitiative,
  });

  // The previous answer stays on screen while the next is in flight. Typing `:`
  // narrows the kinds faster than the answer can arrive, so what is on screen
  // is held to the kinds asked for now rather than the ones asked for a
  // keystroke ago.
  const wanted = active.canCreate ? types : active.types;
  // Shown, so that the list doesn't blink shut, and there to press, but Enter
  // waits for the answer to what is typed.
  const stale =
    query !== active.query || (active.user ? members.isPlaceholderData : suggestions.stale);
  const rows: Row[] = useMemo(() => {
    if (active.user) return (members.data?.items ?? []).map(memberRow);
    const found = suggestions.items
      .filter((suggestion) => !wanted || wanted.includes(suggestion.entity_type))
      .map((suggestion) => suggestionRow(suggestion, kinds));
    if (stale || !active.canCreate || !active.query.trim()) return found;
    // `[[ ]]` is the trigger that can make what it cannot find. The option is
    // last, so it never sits where an existing thing was about to be picked.
    const named = active.query.trim().toLowerCase();
    if (found.some((row) => row.label.toLowerCase() === named)) return found;
    return [...found, createRow(active.query.trim(), t)];
  }, [
    active.user,
    active.canCreate,
    active.query,
    wanted,
    stale,
    members.data,
    suggestions.items,
    kinds,
    t,
  ]);

  const isLoading = active.user
    ? (memberScope !== undefined || inInitiative) && members.isLoading
    : inInitiative && suggestions.isLoading;

  // A new list starts at its top.
  const [prevRows, setPrevRows] = useState(rows);
  if (prevRows !== rows) {
    setPrevRows(rows);
    setSelectedIndex(0);
  }

  // What Enter was pressed on ahead of its answer, whose first row it picks.
  const [awaited, setAwaited] = useState<string | null>(null);
  useEffect(() => {
    if (awaited === null) return;
    if (awaited === active.query && (stale || isLoading)) return;
    setAwaited(null);
    const first = rows[0]?.choose;
    // Making something new is asked for again, with its name in view.
    if (awaited === active.query && first && !("create" in first)) onSelect(first);
  }, [awaited, active.query, stale, isLoading, rows, onSelect]);

  // Words after a name that nobody has are the sentence going on.
  const wentOn = active.user && active.query.includes(" ") && !rows.length;
  useEffect(() => {
    if (!wentOn) return;
    onAway?.(true);
    return () => onAway?.(false);
  }, [wentOn, onAway]);

  const handleKeyDown = useCallback(
    (e: KeyboardEvent) => {
      // A word still being composed has the keys, as the sentence does.
      if (e.isComposing || wentOn) return;
      const waiting = stale || isLoading;
      const picks = e.key === "Enter" || e.key === "Tab";
      if (!rows.length && e.key !== "Escape" && !(picks && waiting)) return;
      switch (e.key) {
        case "ArrowDown":
          e.preventDefault();
          e.stopPropagation();
          setAwaited(null);
          setSelectedIndex((prev) => (prev + 1) % rows.length);
          break;
        case "ArrowUp":
          e.preventDefault();
          e.stopPropagation();
          setAwaited(null);
          setSelectedIndex((prev) => (prev - 1 + rows.length) % rows.length);
          break;
        case "Enter":
        case "Tab":
          e.preventDefault();
          e.stopPropagation();
          if (waiting) setAwaited(active.query);
          else if (rows[selectedIndex]) onSelect(rows[selectedIndex].choose);
          break;
        case "Escape":
          e.preventDefault();
          e.stopPropagation();
          onClose();
          break;
      }
    },
    [rows, selectedIndex, stale, isLoading, wentOn, active.query, onSelect, onClose]
  );

  useEffect(() => {
    document.addEventListener("keydown", handleKeyDown, true);
    return () => {
      document.removeEventListener("keydown", handleKeyDown, true);
    };
  }, [handleKeyDown]);

  const current = rows.length ? `${listId}-${selectedIndex}` : null;
  useEffect(() => {
    if (current === null) return;
    document.getElementById(current)?.scrollIntoView?.({ block: "nearest" });
    field?.setAttribute("aria-controls", listId);
    field?.setAttribute("aria-activedescendant", current);
    return () => {
      field?.removeAttribute("aria-controls");
      field?.removeAttribute("aria-activedescendant");
    };
  }, [field, listId, current]);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (popoverRef.current && !popoverRef.current.contains(e.target as Node)) {
        onClose();
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
    };
  }, [onClose]);

  const shell = cn(
    "absolute z-50 w-64 rounded-md border bg-popover text-popover-foreground shadow-md",
    positionClass
  );

  if (wentOn) return null;

  if (isLoading) {
    return (
      <div ref={popoverRef} style={positionStyle} className={cn(shell, "p-2")}>
        <SkeletonRegion>
          <ListSkeleton rows={3} />
        </SkeletonRegion>
      </div>
    );
  }

  if (!rows.length) {
    // Why there is nothing, which an empty box leaves a reader to guess: the
    // list reaches one initiative, however much the community has.
    const why = () => {
      if (stale) return t("references.searching");
      if (active.user) return t("noPeople");
      if (!inInitiative) return t("noMatches");
      if (!query.trim()) return active.canCreate ? t("references.searchOrCreate") : null;
      return t("references.noMatches", { query });
    };
    const words = why();
    return (
      <div
        ref={popoverRef}
        role="status"
        style={positionStyle}
        className={cn(shell, "space-y-1 p-2")}
      >
        {words && <p className="text-muted-foreground text-sm">{words}</p>}
        {!stale && !active.user && inInitiative && (
          <p className="text-muted-foreground text-xs">{t("references.scopeHint")}</p>
        )}
      </div>
    );
  }

  return (
    <div ref={popoverRef} style={positionStyle} className={cn(shell, "overflow-hidden")}>
      <div
        id={listId}
        role="listbox"
        aria-label={t("mentionPicker")}
        className={cn("max-h-48 overflow-y-auto", stale && "opacity-50")}
      >
        {rows.map((row, index) => (
          <button
            key={row.key}
            type="button"
            id={`${listId}-${index}`}
            role="option"
            aria-selected={index === selectedIndex}
            tabIndex={-1}
            // The text being written keeps the caret.
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => onSelect(row.choose)}
            className={cn(
              "flex w-full cursor-pointer items-center gap-2 px-2 py-1.5 text-left text-sm hover:bg-accent",
              index === selectedIndex && "bg-accent"
            )}
          >
            {row.leading}
            <div className="min-w-0 flex-1">
              <div className="flex min-w-0 items-center gap-2">
                <p className="truncate font-medium">{row.label}</p>
                <StatusLine status={row.status} className="text-xs" />
              </div>
              {row.subtitle && (
                <p className="truncate text-muted-foreground text-xs">{row.subtitle}</p>
              )}
            </div>
          </button>
        ))}
      </div>
    </div>
  );
};
