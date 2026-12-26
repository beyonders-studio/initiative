import { keepPreviousData } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { Archive, ArchiveRestore, Undo2 } from "lucide-react";
import { useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  ContentKind,
  type FormRead,
  type FormResponseRead,
  type FormVersionRead,
} from "@/api/generated/initiativeAPI.schemas";
import { Person, ResponseState } from "@/components/tools/forms/responseParts";
import { CopyLinkEntry, menuGroups, OpenEntries } from "@/components/tools/ItemMenuEntries";
import { useArchiveEntity, useUnarchiveEntity } from "@/hooks/useArchive";
import { useFormResponses, useFormVersion, useReopenFormResponse } from "@/hooks/useForms";
import { useCommunityPath } from "@/lib/communityUrl";
import { questionDefinition } from "@/lib/forms";
import { toast } from "@/lib/mascotToast";
import { formResponseRoute } from "@/lib/tools";
import { ContextMenuContent } from "@/ui/context-menu";
import { DataTable, type DataTableRowWrapperProps } from "@/ui/data-table";
import { DropdownMenuItem } from "@/ui/dropdown-menu";
import { dateTimeFormat } from "@/ui/lib/intl";
import type { AppColumnDef } from "@/ui/lib/table";
import { TableSkeleton } from "@/ui/page-skeletons";
import { buildPropertyColumns } from "@/ui/properties/propertyColumns";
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
    const questions = (version?.sections ?? []).flatMap((section) =>
      section.questions.map((question) => questionDefinition(question.definition))
    );
    return [
      {
        id: "respondent",
        header: t("responses.respondent"),
        cell: ({ row }) => <Person userId={row.original.respondent_id} />,
      },
      ...buildPropertyColumns<FormResponseRead>(questions, (row) => row.answers),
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

/** A response's right-click menu in the tab: what its page offers a writer.
 *  It is sent back to be corrected while the form is open, and archived or
 *  taken back out. */
const ResponseContextMenu = ({
  form,
  response,
}: {
  form: FormRead;
  response: FormResponseRead;
}) => {
  const { t } = useTranslation("forms");
  const reopen = useReopenFormResponse(form.id, {
    onSuccess: () => toast.success(t("response.reopened")),
  });
  const archive = useArchiveEntity({ onSuccess: () => toast.success(t("response.archived")) });
  const unarchive = useUnarchiveEntity({
    onSuccess: () => toast.success(t("response.unarchived")),
  });
  const canWrite = form.can.edit;
  const archived = response.archived_at != null;
  const open = !archived && form.archived_at == null;
  const target = { entityType: ContentKind.form_response, entityId: response.id };
  return (
    <ContextMenuContent>
      {menuGroups([
        [
          <OpenEntries
            key="open"
            to={formResponseRoute(form.initiative_id, form.id, response.id)}
          />,
        ],
        [
          canWrite && open && response.submitted_at ? (
            <DropdownMenuItem
              key="reopen"
              disabled={reopen.isPending}
              onSelect={() => reopen.mutate(response.id)}
            >
              <Undo2 />
              {t("response.reopen")}
            </DropdownMenuItem>
          ) : null,
          <CopyLinkEntry key="link" kind={ContentKind.form_response} id={response.id} />,
        ],
        [
          canWrite && archived ? (
            <DropdownMenuItem
              key="unarchive"
              disabled={unarchive.isPending}
              onSelect={() => unarchive.mutate(target)}
            >
              <ArchiveRestore />
              {t("response.unarchive")}
            </DropdownMenuItem>
          ) : canWrite ? (
            <DropdownMenuItem
              key="archive"
              className="text-destructive"
              disabled={archive.isPending}
              onSelect={() => archive.mutate(target)}
            >
              <Archive />
              {t("response.archive")}
            </DropdownMenuItem>
          ) : null,
        ],
      ])}
    </ContextMenuContent>
  );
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
          rowMenu={(response) => <ResponseContextMenu form={form} response={response} />}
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
