import { useState } from "react";
import { useTranslation } from "react-i18next";

import { useCommunities } from "@/hooks/useCommunities";
import { getErrorMessage } from "@/lib/errorMessage";
import { Button } from "@/ui/button";
import { Input } from "@/ui/input";

/**
 * Where a plug-in goes: each community the person runs, as a button, and,
 * given a `startLabel`, a way to start one, which goes straight on to it.
 * Somebody who runs none and may start none here is told to ask an admin.
 */
export const ChooseCommunity = ({
  exclude = [],
  label,
  startLabel,
  askAnAdmin,
  onChoose,
}: {
  /** Communities not to offer. */
  exclude?: number[];
  /** What a community's button says. */
  label: (community: string) => string;
  /** What the button starting one says. Without it, none is started here. */
  startLabel?: string;
  /** What somebody who runs none and may start none is told. */
  askAnAdmin: string;
  onChoose: (communityId: number) => unknown;
}) => {
  const { t } = useTranslation(["auth", "communities"]);
  const { communities, canCreateCommunities, createCommunity } = useCommunities();
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runs = communities.filter(
    (community) => community.can.seat && !exclude.includes(community.id)
  );

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const made = await createCommunity({ name: newName.trim() });
      await onChoose(made.id);
    } catch (err) {
      setError(getErrorMessage(err, "communities:unableToCreateCommunity"));
      setBusy(false);
    }
  };

  return (
    <>
      {runs.map((community) => (
        <Button
          key={community.id}
          variant="outline"
          className="w-full justify-start"
          onClick={() => void onChoose(community.id)}
        >
          {label(community.name)}
        </Button>
      ))}
      {startLabel && canCreateCommunities ? (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (newName.trim()) void start();
          }}
        >
          <Input
            value={newName}
            onChange={(event) => setNewName(event.target.value)}
            placeholder={t("pluginSignIn.communityName")}
            aria-label={t("pluginSignIn.communityName")}
          />
          <Button type="submit" className="w-full" disabled={busy || !newName.trim()}>
            {startLabel}
          </Button>
          {error ? <p className="text-destructive text-sm">{error}</p> : null}
        </form>
      ) : runs.length === 0 ? (
        <p className="text-center text-muted-foreground text-sm">{askAnAdmin}</p>
      ) : null}
    </>
  );
};
