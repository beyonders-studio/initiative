import { useTranslation } from "react-i18next";

import { Toggle } from "@/ui/toggle";

/** Turns the text into its Markdown, and back. */
export function MarkdownToggle({
  pressed,
  disabled,
  onPress,
}: {
  pressed: boolean;
  disabled: boolean;
  onPress: () => void;
}) {
  const { t } = useTranslation("editor");
  return (
    <Toggle
      size="sm"
      className="shrink-0"
      pressed={pressed}
      disabled={disabled}
      aria-label={t("richText.editMarkdown")}
      title={t("richText.editMarkdown")}
      onMouseDown={(event) => event.preventDefault()}
      onClick={onPress}
    >
      <svg
        aria-hidden
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth={2}
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <rect x="1" y="4" width="22" height="16" rx="2" />
        <path d="M5 15.5v-7l3.5 4 3.5-4v7M17.5 8.5v7M15 13l2.5 2.5L20 13" />
      </svg>
    </Toggle>
  );
}
