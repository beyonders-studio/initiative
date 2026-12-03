import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import type { FormSubject } from "@/api/generated/initiativeAPI.schemas";
import { formAskedIn, getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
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

type Asked = { formId: number; subject?: FormSubject; after?: () => void };

/**
 * A form to fill in over whatever asked for it, and what happens once it is
 * submitted. `refused` handles a change the server refused until a form is
 * answered (a join, an RSVP): the form opens, and the change is sent again
 * once it is submitted; any other refusal is said, in `fallbackKey`'s words
 * where the server's are unknown. The dialog is the caller's to draw, where
 * it stays open whatever opened it (a hover card that closes, a menu).
 */
export const useFillInDialog = (): {
  fillIn: (formId: number, subject?: FormSubject, after?: () => void) => void;
  refused: (retry: () => void, fallbackKey: string) => (error: unknown) => void;
  dialog: ReactNode;
} => {
  const [asked, setAsked] = useState<Asked | null>(null);
  return {
    fillIn: (formId, subject, after) => setAsked({ formId, subject, after }),
    refused: (retry, fallbackKey) => (error) => {
      const form = formAskedIn(error);
      if (form) setAsked({ formId: form.formId, subject: form.subject, after: retry });
      else toast.error(getErrorMessage(error, fallbackKey));
    },
    dialog: asked ? (
      <FormFillInDialog
        open
        onOpenChange={(open) => {
          if (!open) setAsked(null);
        }}
        formId={asked.formId}
        subject={asked.subject}
        onSubmitted={() => asked.after?.()}
      />
    ) : null,
  };
};
