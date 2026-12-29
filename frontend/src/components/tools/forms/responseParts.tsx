/**
 * Small parts a response is shown with wherever it is listed: who gave it,
 * by their id, and where it stands.
 */

import { useTranslation } from "react-i18next";

import {
  type FormResponseRead,
  type PropertySummary,
  PropertyType,
} from "@/api/generated/initiativeAPI.schemas";
import { useMentionedPerson } from "@/hooks/useMentionedPeople";
import { Badge } from "@/ui/badge";
import { PropertyValueCell } from "@/ui/properties/PropertyValueCell";

/** A person by their id, drawn as a table draws a person field. */
export const Person = ({
  userId,
  variant = "cell",
}: {
  userId: number | null | undefined;
  variant?: "cell" | "chip";
}) => {
  const { person } = useMentionedPerson(userId);
  const summary: PropertySummary = {
    property_id: 0,
    name: "",
    type: PropertyType.user_reference,
    owner: null,
    owner_id: null,
    own: false,
    install_id: null,
    key: null,
    options: null,
    currency: null,
    counter: null,
    value: person ?? (userId == null ? null : { id: userId }),
  };
  return <PropertyValueCell summary={summary} variant={variant} />;
};

/** Where a response stands, in the order it is read: archived, then whether
 *  it still counts, then submitted or still a draft. */
export const responseState = (
  response: Pick<FormResponseRead, "archived_at" | "submitted_at" | "counts">
): "archived" | "stale" | "submitted" | "draft" =>
  response.archived_at
    ? "archived"
    : response.counts === false
      ? "stale"
      : response.submitted_at
        ? "submitted"
        : "draft";

/** A response's state, as a badge. */
export const ResponseState = ({
  response,
}: {
  response: Pick<FormResponseRead, "archived_at" | "submitted_at" | "counts">;
}) => {
  const { t } = useTranslation("forms");
  const state = responseState(response);
  return (
    <Badge variant={state === "submitted" ? "secondary" : "outline"}>{t(`states.${state}`)}</Badge>
  );
};
