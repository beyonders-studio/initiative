import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { useFormRead } from "@/hooks/useForms";
import type { DialogProps } from "@/types/dialog";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/ui/dialog";

import { FormFillIn, type FormFillInProps } from "./FormFillIn";

/** Keeps the dialog open from outside it: a form that has to be answered. */
const stay = (event: Event) => event.preventDefault();

/**
 * A form to fill in, over the page that asked for it: a join, an entry form,
 * an RSVP. It closes once the response is submitted.
 */
export const FormFillInDialog = ({
  open,
  onOpenChange,
  onSubmitted,
  dismissible = true,
  notice,
  footer,
  ...props
}: DialogProps &
  FormFillInProps & {
    /** False for a form that has to be answered: nothing but submitting it
     *  closes the dialog. */
    dismissible?: boolean;
    /** Said under the form's introduction: why it is asked here. */
    notice?: ReactNode;
    /** Drawn below the form: what can be done instead of answering. */
    footer?: ReactNode;
  }) => {
  const { t } = useTranslation("forms");
  const form = useFormRead(props.communityId, open ? props.formId : null).data;

  return (
    <Dialog open={open} onOpenChange={dismissible ? onOpenChange : undefined}>
      <DialogContent
        className="sm:max-w-2xl"
        showCloseButton={dismissible}
        onEscapeKeyDown={dismissible ? undefined : stay}
        onInteractOutside={dismissible ? undefined : stay}
      >
        <DialogHeader>
          <DialogTitle>{form?.name ?? t("fill.title")}</DialogTitle>
          {form?.description ? (
            <DialogDescription className="whitespace-pre-line">
              {form.description}
            </DialogDescription>
          ) : null}
          {notice}
        </DialogHeader>
        <DialogBody>
          {open ? (
            <FormFillIn
              {...props}
              onSubmitted={(response) => {
                onSubmitted?.(response);
                onOpenChange(false);
              }}
            />
          ) : null}
        </DialogBody>
        {footer ? <DialogFooter>{footer}</DialogFooter> : null}
      </DialogContent>
    </Dialog>
  );
};
