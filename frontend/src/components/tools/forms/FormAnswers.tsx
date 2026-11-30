import { useTranslation } from "react-i18next";

import type { FormSectionRead, PropertySummary } from "@/api/generated/initiativeAPI.schemas";
import { answersOf, isShown } from "@/lib/forms";
import { PropertyValueCell } from "@/ui/properties/PropertyValueCell";
import { isEmptyPropertyValue } from "@/ui/properties/propertyHelpers";

/**
 * A response's answers, under the wording of the version they answered:
 * each section its answers showed, each question over what was given.
 */
export const FormAnswers = ({
  sections,
  answers,
  updatedAt,
}: {
  sections: FormSectionRead[];
  answers: readonly PropertySummary[] | undefined;
  /** When the response last changed, which a signature made before it says. */
  updatedAt?: string | null;
}) => {
  const { t } = useTranslation("forms");
  const byProperty = new Map((answers ?? []).map((answer) => [answer.property_id, answer]));
  const given = answersOf(sections, answers);

  return (
    <div className="space-y-6">
      {sections
        .filter((section) => isShown(section, given))
        .map((section) => (
          <section key={section.key} className="space-y-3">
            {section.title ? <h3 className="font-semibold text-base">{section.title}</h3> : null}
            <dl className="space-y-4">
              {section.questions.map((question) => {
                const answer = byProperty.get(question.definition.id);
                return (
                  <div key={question.key} className="space-y-1">
                    <dt className="font-medium text-muted-foreground text-sm">
                      {question.definition.name}
                    </dt>
                    <dd className="min-w-0 text-sm">
                      {answer && !isEmptyPropertyValue(answer.value) ? (
                        <PropertyValueCell summary={answer} updatedAt={updatedAt} />
                      ) : (
                        <span className="text-muted-foreground">{t("answers.none")}</span>
                      )}
                    </dd>
                  </div>
                );
              })}
            </dl>
          </section>
        ))}
    </div>
  );
};
