import { createFileRoute } from "@tanstack/react-router";

import { BillingPage } from "@/pages/my/settings/BillingPage";

export const Route = createFileRoute("/_serverRequired/_authenticated/profile/billing")({
  component: BillingPage,
});
