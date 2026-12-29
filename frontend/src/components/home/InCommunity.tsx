import { type ReactNode, useContext } from "react";

import { CommunityContext, isReadOnly } from "@/hooks/useCommunities";

/** What is drawn inside acts in `communityId`, as that community's pages do:
 *  a row's menu, whose task may be any community's, or its activity. */
export const InCommunity = ({
  communityId,
  children,
}: {
  communityId: number | null;
  children: ReactNode;
}) => {
  const context = useContext(CommunityContext);
  if (!context || communityId === null) return children;
  const activeCommunity = context.communities.find((each) => each.id === communityId) ?? null;
  return (
    <CommunityContext.Provider
      value={{
        ...context,
        activeCommunityId: communityId,
        activeCommunity,
        activeCommunityReadOnly: isReadOnly(activeCommunity),
      }}
    >
      {children}
    </CommunityContext.Provider>
  );
};
