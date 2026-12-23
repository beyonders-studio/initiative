import { useTranslation } from "react-i18next";

import { acceptLegalDocuments } from "@/api/generated/users/users";
import { LegalDocumentLinks } from "@/components/auth/LegalNotice";
import { useApiMutation } from "@/hooks/useApiMutation";
import { useAuth } from "@/hooks/useAuth";
import { getErrorMessage } from "@/lib/errorMessage";
import { Button } from "@/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/ui/card";

/**
 * The screen an account meets when it hasn't agreed to the current version of
 * this deployment's terms and privacy policy: a new version was published, or
 * an identity provider made the account and it never met the signup form.
 *
 * As on the handle and age screens there is no decline: declining is signing
 * out, which they can already do.
 */
export const AcceptTerms = () => {
  const { t } = useTranslation(["legal", "common"]);
  const { refreshUser, logout } = useAuth();
  const accept = useApiMutation({
    mutationFn: async () => {
      await acceptLegalDocuments();
      await refreshUser();
    },
  });

  return (
    <div className="flex min-h-app items-center justify-center p-4">
      <Card className="w-full max-w-md">
        <CardHeader>
          <CardTitle>{t("legal:accept.title")}</CardTitle>
          <CardDescription>{t("legal:accept.subtitle")}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <LegalDocumentLinks />
          {accept.error && (
            <p className="text-destructive text-sm">
              {getErrorMessage(accept.error, "legal:acceptError")}
            </p>
          )}
          <Button className="w-full" disabled={accept.isPending} onClick={() => accept.mutate()}>
            {accept.isPending ? t("common:submitting") : t("legal:accept.submit")}
          </Button>
          <Button type="button" variant="ghost" className="w-full" onClick={() => void logout()}>
            {t("legal:accept.signOut")}
          </Button>
        </CardContent>
      </Card>
    </div>
  );
};
