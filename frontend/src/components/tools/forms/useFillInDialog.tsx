import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import type { FormSubject } from "@/api/generated/initiativeAPI.schemas";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { Button } from "@/ui/button";

import { FormFillInDialog } from "./FormFillInDialog";

/** Fill in, beside a form something asks for. */
export const FillInButton = ({ onClick }: { onClick: () => void }) => {
  const { t } = useTranslation("forms");
  return (
    <Button type="button" variant="outline" size="sm" onClick={onClick}>
      {t("part.fillIn")}
    </Button>
  );
};

type Asked = { formId: number; subject?: FormSubject; then?: () => void };

/**
 * A form to fill in over whatever asked for it, and what happens once it is
 * submitted: a join or an RSVP the form held back is sent again. The dialog
 * is the caller's to draw, where it stays open whatever opened it (a hover
 * card that closes, a menu).
 */
export const useFillInDialog = (): {
  fillIn: (formId: number, subject?: FormSubject, then?: () => void) => void;
  dialog: ReactNode;
} => {
  const communityId = useActiveCommunityId();
  const [asked, setAsked] = useState<Asked | null>(null);
  return {
    fillIn: (formId, subject, then) => setAsked({ formId, subject, then }),
    dialog: asked ? (
      <FormFillInDialog
        open
        onOpenChange={(open) => {
          if (!open) setAsked(null);
        }}
        communityId={communityId}
        formId={asked.formId}
        subject={asked.subject}
        onSubmitted={() => asked.then?.()}
      />
    ) : null,
  };
};
