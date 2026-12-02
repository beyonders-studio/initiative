import { TriangleAlert } from "lucide-react";
import { Component, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

/** One widget failing draws its own error, not the page's. */
export class WidgetBoundary extends Component<
  { title: string; children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? <WidgetFailed title={this.props.title} /> : this.props.children;
  }
}

function WidgetFailed({ title }: { title: string }) {
  const { t } = useTranslation("home");
  return (
    <div className="flex h-full min-h-24 flex-col items-center justify-center gap-2 rounded-xl border border-destructive/40 p-4 text-center text-destructive text-sm">
      <TriangleAlert className="size-5" aria-hidden="true" />
      {t("widgetError", { title })}
    </div>
  );
}
