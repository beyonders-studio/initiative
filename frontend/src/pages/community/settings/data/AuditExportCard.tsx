import { subDays } from "date-fns";
import { FileDown } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  getReadAuditExportQueryKey,
  useReadAuditExport,
  useRequestAuditExport,
} from "@/api/generated/communities/communities";
import { AuditExportFormat, AuditExportStatus } from "@/api/generated/initiativeAPI.schemas";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { useActiveCommunityId } from "@/hooks/useActiveCommunityId";
import { useBillingPortal } from "@/hooks/useBillingPortal";
import { useCommunities } from "@/hooks/useCommunities";
import { holdsBillingSeat } from "@/lib/billingSummary";
import { getErrorMessage } from "@/lib/errorMessage";
import { toast } from "@/lib/mascotToast";
import { queryClient } from "@/lib/queryClient";
import { Badge } from "@/ui/badge";
import { Button } from "@/ui/button";
import { DateTimePicker } from "@/ui/date-time-picker";
import { Field } from "@/ui/field";
import { formatDateTime, fromLocalDateTimeInput, toLocalDateTimeInput } from "@/ui/lib/formatDate";
import { browserTimezone } from "@/ui/lib/timezones";
import { RelativeTime } from "@/ui/relative-time";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/ui/select";

const POLL_MS = 15_000;

const STATUS_VARIANT = {
  pending: "secondary",
  running: "secondary",
  ready: "default",
  failed: "destructive",
  refused: "destructive",
  expired: "outline",
} as const satisfies Record<AuditExportStatus, string>;

const isOpen = (status?: AuditExportStatus) =>
  status === AuditExportStatus.pending || status === AuditExportStatus.running;

/** Settings → Data: the audit log's entries about this community, between two
 * times. The file never comes through here: whoever asks is emailed a link. */
export function AuditExportCard() {
  const { t } = useTranslation(["exports", "errors"]);
  const communityId = useActiveCommunityId();
  const { activeCommunity } = useCommunities();
  const { canSell, openPortal } = useBillingPortal();

  const [from, setFrom] = useState(() =>
    toLocalDateTimeInput(subDays(new Date(), 30).toISOString())
  );
  const [to, setTo] = useState(() => toLocalDateTimeInput(new Date().toISOString()));
  const [format, setFormat] = useState<AuditExportFormat>(AuditExportFormat.csv);

  const { data: state } = useReadAuditExport(communityId, {
    query: {
      refetchInterval: (query) => (isOpen(query.state.data?.latest?.status) ? POLL_MS : false),
    },
  });
  const request = useRequestAuditExport({
    mutation: {
      onSuccess: () => toast.success(t("auditLog.requested")),
      onError: (error) => toast.error(getErrorMessage(error, "exports:auditLog.requestFailed")),
      onSettled: () =>
        queryClient.invalidateQueries({ queryKey: getReadAuditExportQueryKey(communityId) }),
    },
  });

  if (!state?.offered) return null;

  if (!state.included) {
    return (
      <SettingsSection title={t("auditLog.title")} description={t("auditLog.description")}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-muted-foreground text-sm">{t("auditLog.notIncluded")}</p>
          {canSell && holdsBillingSeat(activeCommunity) ? (
            <Button size="sm" onClick={() => void openPortal(communityId, "upgrade")}>
              {t("auditLog.changePlan")}
            </Button>
          ) : null}
        </div>
      </SettingsSection>
    );
  }

  const startsAt = fromLocalDateTimeInput(from);
  const endsAt = fromLocalDateTimeInput(to);
  const outOfOrder = Boolean(startsAt && endsAt && startsAt >= endsAt);
  const latest = state.latest;

  return (
    <SettingsSection title={t("auditLog.title")} description={t("auditLog.description")}>
      {latest ? (
        <div className="space-y-2 rounded-lg border p-3 text-sm">
          <p className="font-medium">{t("auditLog.last")}</p>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <Badge variant={STATUS_VARIANT[latest.status]}>
              {t(`auditLog.status.${latest.status}`)}
            </Badge>
            <span className="text-muted-foreground">
              {t("auditLog.range", {
                from: formatDateTime(latest.starts_at),
                to: formatDateTime(latest.ends_at),
              })}
            </span>
            <RelativeTime className="text-muted-foreground" date={latest.created_at} />
          </div>
          <p className="text-muted-foreground text-xs">{t(`auditLog.note.${latest.status}`)}</p>
        </div>
      ) : null}
      <div className="grid grid-cols-pair gap-4">
        <Field label={t("auditLog.from")}>
          <DateTimePicker value={from} onChange={setFrom} />
        </Field>
        <Field
          label={t("auditLog.to")}
          hint={t("auditLog.zone", { zone: browserTimezone() })}
          error={outOfOrder ? t("errors:AUDIT_EXPORT_RANGE_INVALID") : undefined}
        >
          <DateTimePicker value={to} onChange={setTo} />
        </Field>
        <Field label={t("auditLog.format")}>
          <Select value={format} onValueChange={(value) => setFormat(value as AuditExportFormat)}>
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {Object.values(AuditExportFormat).map((value) => (
                <SelectItem key={value} value={value}>
                  {t(`auditLog.${value}`)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
      </div>
      <Button
        disabled={!startsAt || !endsAt || outOfOrder || request.isPending || isOpen(latest?.status)}
        onClick={() => {
          if (!startsAt || !endsAt) return;
          request.mutate({
            communityId,
            data: { starts_at: startsAt, ends_at: endsAt, format },
          });
        }}
      >
        <FileDown className="h-4 w-4" />
        {t("auditLog.request")}
      </Button>
    </SettingsSection>
  );
}
