import { MessageSquare } from "lucide-react";
import { useTranslation } from "react-i18next";

import { useSearchMembers } from "@/hooks/useUsers";
import { MemberPicker, type MemberScope } from "@/ui/member-picker";

/** One row of the plan's `people` list.
 *
 * Declared here rather than imported: a job's `plan` crosses the wire as a
 * free-form object (the shape depends on which importer produced it), so the
 * generated client has no type for what is inside it. */
export interface PlanPerson {
  handle: string;
  name?: string | null;
  comment_count?: number;
  suggested_user_id?: number | null;
}

export interface ImportPeopleStepProps {
  /** Everyone the archive quotes, most-quoted first (the plan's order). */
  people: PlanPerson[];
  /** Source handle → the account chosen for it, or null for "leave it". */
  value: Record<string, number | null>;
  onChange: (next: Record<string, number | null>) => void;
  /** Who may be picked: the community's members unless it says otherwise. */
  scope?: MemberScope;
  /** What to say first, in place of what an import does. */
  note?: string;
}

/** Who each name in the archive is, here.
 *
 * An export names people by the handle they had where it came from, and only
 * a person can say whether that is the same person as somebody on this
 * server. Rows arrive pre-filled where the handle matched a member exactly;
 * everything else is blank, because a display name that merely looks similar
 * is how one person's words end up under another person's face.
 *
 * Leaving a row blank is a real answer, not an unfinished one: those comments
 * keep the name they arrived with and are credited to no account at all. */
export function ImportPeopleStep({
  people,
  value,
  onChange,
  scope = { type: "community" },
  note,
}: ImportPeopleStepProps) {
  const { t } = useTranslation("imports");
  const searchMembers = useSearchMembers();

  return (
    <div className="space-y-4">
      <p className="text-muted-foreground text-xs">{note ?? t("wizard.people.note")}</p>
      {note ? null : <p className="text-muted-foreground text-xs">{t("wizard.people.access")}</p>}
      <ul className="space-y-3">
        {people.map((person) => {
          const who = person.name?.trim() || person.handle;
          return (
            <li key={person.handle} className="space-y-1.5 rounded-lg border p-3">
              {/* Not a <label htmlFor>: the control below is a combobox, which
                  takes its accessible name from aria-label rather than from a
                  label pointing at it. */}
              <p className="font-medium text-sm">{who}</p>
              <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-muted-foreground text-xs">
                {who !== person.handle && <span className="font-mono">{person.handle}</span>}
                {!!person.comment_count && (
                  <span className="inline-flex items-center gap-1">
                    <MessageSquare className="h-3 w-3 shrink-0" />
                    {t("wizard.people.comments", { count: person.comment_count })}
                  </span>
                )}
              </p>
              <MemberPicker
                searchMembers={searchMembers}
                scope={scope}
                value={value[person.handle] ?? null}
                onChange={(id) => onChange({ ...value, [person.handle]: id })}
                placeholder={t("wizard.people.unmapped")}
                aria-label={t("wizard.people.pickerLabel", { name: who })}
              />
            </li>
          );
        })}
      </ul>
    </div>
  );
}
