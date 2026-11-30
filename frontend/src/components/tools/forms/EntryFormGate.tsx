import { LogOut } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { CommunityRead } from "@/api/generated/initiativeAPI.schemas";
import { LeaveCommunityDialog } from "@/components/communities/LeaveCommunityDialog";
import { refreshEntryForm, useEntryForm } from "@/hooks/useForms";
import { Button } from "@/ui/button";
import { dateTimeFormat } from "@/ui/lib/intl";

import { FormFillInDialog } from "./FormFillInDialog";

/**
 * The community's entry form, in front of everything else in it, for a
 * newcomer who has yet to answer it: with when their time runs out, and the
 * way out of the community for someone who would rather not answer. Nothing
 * else closes it. It goes once they submit it.
 */
export const EntryFormGate = ({ community }: { community: CommunityRead }) => {
  const { t, i18n } = useTranslation("forms");
  const owed = useEntryForm(community.id).data?.owed;
  // The form answered here, gone at once rather than when the read comes back.
  const [answered, setAnswered] = useState<number | null>(null);
  const [leaving, setLeaving] = useState(false);
  if (!owed || answered === owed.form_id) return null;
  const due = dateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" }).format(
    new Date(owed.due_at)
  );
  return (
    <>
      <FormFillInDialog
        open
        onOpenChange={() => {}}
        dismissible={false}
        communityId={community.id}
        formId={owed.form_id}
        notice={<p className="text-sm">{t("entry.due", { date: due })}</p>}
        footer={
          <Button type="button" variant="ghost" onClick={() => setLeaving(true)}>
            <LogOut className="h-4 w-4" />
            {t("entry.leave")}
          </Button>
        }
        onSubmitted={() => {
          setAnswered(owed.form_id);
          void refreshEntryForm(community.id);
        }}
      />
      <LeaveCommunityDialog community={community} open={leaving} onOpenChange={setLeaving} />
    </>
  );
};
