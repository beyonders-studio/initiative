import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type FormQuestionAnswers,
  type FormQuestionRead,
  type FormRead,
  MetadataType,
} from "@/api/generated/initiativeAPI.schemas";
import { useFormSummary, useFormVersion } from "@/hooks/useForms";
import { COUNTED_TYPES } from "@/lib/forms";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";
import { numberFormat } from "@/ui/lib/intl";
import { Progress } from "@/ui/progress";
import { Skeleton } from "@/ui/skeleton";
import { StatusMessage } from "@/ui/status-message";

import { VersionPicker } from "./VersionPicker";

/** One option's line: its name, a bar as long as its share, and the count. */
type OptionLine = { value: string; label: string; count: number };

/** What each counted answer is called: a choice's options by their labels,
 *  a box as ticked or not, and a scale by each figure given. */
const optionLines = (
  question: FormQuestionRead,
  answers: FormQuestionAnswers | undefined,
  box: { checked: string; unchecked: string }
): OptionLine[] => {
  const counts = new Map((answers?.options ?? []).map((option) => [option.value, option.count]));
  const { type, options } = question.definition;
  if (type === MetadataType.select || type === MetadataType.multi_select) {
    return (options ?? []).map((option) => ({
      value: option.value,
      label: option.label,
      count: counts.get(option.value) ?? 0,
    }));
  }
  if (type === MetadataType.checkbox) {
    return ["true", "false"].map((value) => ({
      value,
      label: value === "true" ? box.checked : box.unchecked,
      count: counts.get(value) ?? 0,
    }));
  }
  return [...counts.entries()]
    .sort(([a], [b]) => Number(a) - Number(b))
    .map(([value, count]) => ({ value, label: value, count }));
};

/**
 * The Summary tab, for a writer: how a version's submitted responses
 * answered each question. A count per option for a choice, a box or a
 * scale, and how many answered the rest.
 */
export const FormSummaryTab = ({ communityId, form }: { communityId: number; form: FormRead }) => {
  const { t, i18n } = useTranslation("forms");
  const [versionId, setVersionId] = useState(form.current_version_id);
  const version = useFormVersion(communityId, form.id, versionId);
  const summary = useFormSummary(communityId, form.id, versionId, versionId !== null);

  if (versionId === null) {
    return <p className="text-muted-foreground text-sm">{t("responses.unpublished")}</p>;
  }
  if (summary.isError || version.isError) {
    return <StatusMessage onRetry={() => void summary.refetch()} />;
  }
  if (!summary.data || !version.data) return <Skeleton className="h-64 w-full" />;

  const total = summary.data.responses;
  const byKey = new Map(summary.data.questions.map((question) => [question.key, question]));
  const percent = numberFormat(i18n.language, { style: "percent", maximumFractionDigits: 0 });
  const questions = version.data.sections.flatMap((section) => section.questions);
  const box = { checked: t("summary.checked"), unchecked: t("summary.unchecked") };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-muted-foreground text-sm">{t("summary.total", { count: total })}</p>
        <VersionPicker
          communityId={communityId}
          form={form}
          value={versionId}
          onChange={setVersionId}
        />
      </div>
      <div className="grid grid-cols-fill-80/2 items-start gap-4">
        {questions.map((question) => {
          const answers = byKey.get(question.key);
          const answered = answers?.answered ?? 0;
          return (
            <Card key={question.key}>
              <CardHeader>
                <CardTitle className="text-base">{question.definition.name}</CardTitle>
                <CardDescription>
                  {t("summary.answered", { count: answered, total })}
                </CardDescription>
              </CardHeader>
              {COUNTED_TYPES.has(question.definition.type) ? (
                <CardContent>
                  <ul className="space-y-3" aria-label={question.definition.name}>
                    {optionLines(question, answers, box).map((line) => {
                      const share = total > 0 ? line.count / total : 0;
                      return (
                        <li key={line.value} className="space-y-1">
                          <div className="flex items-baseline justify-between gap-2 text-sm">
                            <span className="min-w-0 truncate">{line.label}</span>
                            <span className="shrink-0 text-muted-foreground tabular-nums">
                              {t("summary.optionCount", {
                                count: line.count,
                                percent: percent.format(share),
                              })}
                            </span>
                          </div>
                          <Progress value={share * 100} aria-label={line.label} />
                        </li>
                      );
                    })}
                  </ul>
                </CardContent>
              ) : null}
            </Card>
          );
        })}
      </div>
    </div>
  );
};
