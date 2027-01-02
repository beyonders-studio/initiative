import { useState } from "react";
import { useTranslation } from "react-i18next";

import { MentionComposer } from "@/components/markdown/MentionComposer";
import { usePastedImages } from "@/hooks/usePastedImages";
import { Button } from "@/ui/button";

interface CommentInputProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: (content: string) => void;
  placeholder?: string;
  submitLabel?: string;
  isSubmitting?: boolean;
  initiativeId: number;
  /** The thing being commented on, as a reference (`file:12`). A comment
   *  does not point at what it is a remark about — that is the page it is
   *  already on — so it is never offered. */
  subject?: string | null;
  error?: string | null;
  onClearError?: () => void;
  autoFocus?: boolean;
  compact?: boolean;
  /** When set, a Cancel button sits beside Submit and Escape dismisses. */
  onCancel?: () => void;
  cancelLabel?: string;
}

export const CommentInput = ({
  value,
  onChange,
  onSubmit,
  placeholder,
  submitLabel,
  isSubmitting = false,
  initiativeId,
  subject,
  error,
  onClearError,
  autoFocus = false,
  compact = false,
  onCancel,
  cancelLabel,
}: CommentInputProps) => {
  const { t } = useTranslation(["comments", "common"]);
  const resolvedPlaceholder = placeholder ?? t("placeholder");
  const resolvedSubmitLabel = submitLabel ?? t("postComment");
  const uploadImage = usePastedImages();

  const [uploading, setUploading] = useState(false);

  const submit = () => {
    const trimmed = value.trim();
    if (trimmed && !isSubmitting && !uploading) onSubmit(trimmed);
  };

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
      className="space-y-2"
    >
      <MentionComposer
        value={value}
        onChange={(next) => {
          onChange(next);
          onClearError?.();
        }}
        initiativeId={initiativeId}
        subject={subject}
        onUploadImage={uploadImage}
        onUploading={setUploading}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
            e.preventDefault();
            submit();
            return;
          }
          // The mention picker claims Escape first; a second press dismisses
          // the whole field.
          if (e.key === "Escape" && onCancel) {
            e.preventDefault();
            onCancel();
          }
        }}
        aria-label={resolvedPlaceholder}
        placeholder={resolvedPlaceholder}
        disabled={isSubmitting}
        autoFocus={autoFocus}
        compact={compact}
        // A comment's headings are kept to the size of its words.
        className="[&_h1]:text-base [&_h2]:text-base [&_h3]:text-sm"
      />

      {error && <p className="text-destructive text-sm">{error}</p>}

      <div className="flex items-center justify-end gap-2">
        {onCancel && (
          <Button
            type="button"
            variant="ghost"
            size={compact ? "sm" : "default"}
            onClick={onCancel}
            disabled={isSubmitting}
          >
            {cancelLabel ?? t("common:cancel")}
          </Button>
        )}
        <Button
          type="submit"
          disabled={isSubmitting || uploading || value.trim().length === 0}
          size={compact ? "sm" : "default"}
        >
          {isSubmitting ? t("posting") : resolvedSubmitLabel}
        </Button>
      </div>
    </form>
  );
};
