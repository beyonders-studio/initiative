/**
 * What the front door's three pages need to know about the deployment they
 * are on, asked once and shared: whether somebody may make an account here,
 * whether plans may be shown at all, and whether it links to the demo.
 *
 * Plans show only where a billing portal is configured, sales are not paused
 * and this device may sell: always on the web and the desktop app, and in a
 * phone app only where its store allows a link to a web purchase
 * (`@/lib/storeSelling`). While sales are paused, the front
 * page takes requests for a paid plan instead, where the server says it can.
 */

import { useBootstrapStatus } from "@/api/generated/auth/auth";
import { useAppConfig } from "@/hooks/useAppConfig";
import { useBillingCatalog } from "@/hooks/useBillingCatalog";
import { useServer } from "@/hooks/useServer";
import { isCloudOrigin } from "@/lib/cloud";
import { useStoreSellingAnswer } from "@/lib/storeSelling";

export const useFrontDoor = () => {
  const appConfig = useAppConfig();
  const { billing } = appConfig;

  const bootstrap = useBootstrapStatus({ query: { staleTime: 60_000 } });
  // Until the server answers, the page offers sign-up: most deployments allow
  // it, and the button leaving is better than the button arriving late.
  const registrationOpen = bootstrap.data?.public_registration_enabled !== false;

  const onCloud = isCloudOrigin(useServer().getServerOrigin());
  // The demo is ours, so only Initiative Cloud and the demo itself point to it.
  const offersDemo = onCloud || bootstrap.data?.demo === true;

  const sellsHere = useStoreSellingAnswer();
  const sellsPlans = billing != null && !billing.sales_paused && sellsHere === true;
  // The paused-sales note and its request form speak of paid plans, so they follow
  // the device's answer as the plans do.
  const salesPaused = billing?.sales_paused === true && sellsHere === true;
  const takesPlanRequests = salesPaused && billing?.takes_plan_requests === true;
  const catalog = useBillingCatalog(sellsPlans ? billing?.url : undefined);
  // The header offers Pricing only once there is a price book to show.
  const showsPricing = sellsPlans && catalog.data != null && !catalog.isError;

  // Still loading while a phone's store has not said whether it may sell.
  const isLoading = appConfig.isLoading || sellsHere === undefined;

  return {
    ...appConfig,
    isLoading,
    registrationOpen,
    onCloud,
    offersDemo,
    sellsPlans,
    salesPaused,
    takesPlanRequests,
    catalog,
    showsPricing,
  };
};
