import { keepPreviousData } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  FormRead,
  FormResponseRead,
  FormVersionRead,
} from "@/api/generated/initiativeAPI.schemas";
import { Person, ResponseState } from "@/components/tools/forms/responseParts";
import { useFormResponses, useFormVersion } from "@/hooks/useForms";
import { useCommunityPath } from "@/lib/communityUrl";
import { formResponseRoute } from "@/lib/tools";
import { DataTable, type DataTableRowWrapperProps } from "@/ui/data-table";
import { dateTimeFormat } from "@/ui/lib/intl";
import type { AppColumnDef } from "@/ui/lib/table";
import { TableSkeleton } from "@/ui/page-skeletons";
import { PropertyValueCell } from "@/ui/properties/PropertyValueCell";
import { StatusMessage } from "@/ui/status-message";
import { TableRow } from "@/ui/table";

import { VersionPicker } from "./VersionPicker";

const PAGE_SIZE = 25;

/** A version's responses, one column per question it asks. */
const useResponseColumns = (
  form: FormRead,
  version: FormVersionRead | undefined
): AppColumnDef<FormResponseRead>[] => {
  const { t, i18n } = useTranslation("forms");
  const gp = useCommunityPath();
  return useMemo<AppColumnDef<FormResponseRead>[]>(() => {
    const when = dateTimeFormat(i18n.language, { dateStyle: "medium", timeStyle: "short" });
    const questions = (version?.sections ?? []).flatMap((section) => section.questions);
    return [
      {
        id: "respondent",
        header: t("responses.respondent"),
        cell: ({ row }) => <Person userId={row.original.respondent_id} />,
      },
      ...questions.map(
        (question): AppColumnDef<FormResponseRead> => ({
          id: `question-${question.key}`,
          header: question.definition.name,
          cell: ({ row }) => {
            const answer = row.original.answers?.find(
              (each) => each.property_id === question.definition.id
            );
            return answer ? <PropertyValueCell summary={answer} variant="cell" /> : null;
          },
        })
      ),
      {
        id: "version",
        header: t("responses.version"),
        cell: ({ row }) => row.original.version_number ?? "",
      },
      {
        id: "state",
        header: t("responses.state"),
        cell: ({ row }) => <ResponseState response={row.original} />,
      },
      {
        id: "submitted",
        header: t("responses.submitted"),
        // The link every row opens on, for a keyboard as well as a click.
        cell: ({ row }) => (
          <Link
            to={gp(formResponseRoute(form.initiative_id, form.id, row.original.id))}
            className="whitespace-nowrap hover:underline"
          >
            {row.original.submitted_at
              ? when.format(new Date(row.original.submitted_at))
              : t("responses.notSubmitted")}
          </Link>
        ),
      },
    ];
  }, [form.id, form.initiative_id, version, t, i18n.language, gp]);
};

/**
 * The Responses tab, for a writer: everyone's responses to one version, the
 * current one unless another is picked, a page at a time. A row opens the
 * response's page.
 */
export const FormResponsesTab = ({ form }: { form: FormRead }) => {
  const { t } = useTranslation("forms");
  const navigate = useNavigate();
  const gp = useCommunityPath();
  const [versionId, setVersionId] = useState(form.current_version_id);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(PAGE_SIZE);
  const version = useFormVersion(form.id, versionId).data;
  // The page on screen stays while the next one is read.
  const query = useFormResponses(
    form.id,
    { version_id: versionId, page, page_size: pageSize },
    { enabled: versionId !== null, placeholderData: keepPreviousData }
  );
  const columns = useResponseColumns(form, version);

  const rowWrapper = useCallback(
    ({ row, children }: DataTableRowWrapperProps<FormResponseRead>) => (
      <TableRow
        className="cursor-pointer"
        onClick={(event) => {
          // A link or a control inside the row does its own thing.
          if ((event.target as HTMLElement).closest("a, button")) return;
          void navigate({
            to: gp(formResponseRoute(form.initiative_id, form.id, row.original.id)),
          });
        }}
      >
        {children}
      </TableRow>
    ),
    [navigate, gp, form.initiative_id, form.id]
  );

  if (versionId === null) {
    return <p className="text-muted-foreground text-sm">{t("responses.unpublished")}</p>;
  }
  if (query.isError && !query.data) return <StatusMessage onRetry={() => void query.refetch()} />;

  const total = query.data?.total_count ?? 0;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-muted-foreground text-sm">{t("responses.count", { count: total })}</p>
        <VersionPicker
          form={form}
          value={versionId}
          onChange={(next) => {
            setVersionId(next);
            setPage(1);
          }}
        />
      </div>
      {query.isLoading || !version ? (
        <TableSkeleton rows={4} columns={5} />
      ) : total === 0 ? (
        <p className="text-muted-foreground text-sm">{t("responses.empty")}</p>
      ) : (
        <DataTable
          columns={columns}
          data={query.data?.items ?? []}
          getRowId={(response) => String(response.id)}
          rowWrapper={rowWrapper}
          enablePagination
          manualPagination
          pageIndex={page - 1}
          pageCount={Math.max(1, Math.ceil(total / pageSize))}
          rowCount={total}
          onPaginationChange={(next) => {
            if (next.pageSize !== pageSize) {
              setPageSize(next.pageSize);
              setPage(1);
            } else {
              setPage(next.pageIndex + 1);
            }
          }}
        />
      )}
    </div>
  );
};
