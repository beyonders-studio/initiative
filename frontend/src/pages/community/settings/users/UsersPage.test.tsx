/**
 * The seat-cap notice on Settings › Users.
 *
 * A full community mints no invite, and what the admin can do about it depends on
 * the deployment: self-hosted, the cap is the operator's to lift, so the copy
 * says to ask one. Where a billing portal exists the cap comes with the plan —
 * no operator is reachable to raise it — so the notice names the plan and
 * offers the way to change it.
 */
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  buildCommunity,
  buildInitiative,
  buildInitiativeRole,
  buildUserCommunityMember,
  buildUserSummary,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import type {
  CommunityAuthOption,
  CommunityBanRead,
  CommunityInviteRead,
  CommunityJoinRequestRead,
  CommunityRead,
  UserCommunityMember,
} from "@/api/generated/initiativeAPI.schemas";

const state = vi.hoisted(() => ({
  billing: null as { url: string } | null,
  members: [] as UserCommunityMember[],
  authOptions: [] as CommunityAuthOption[],
  invites: [] as CommunityInviteRead[],
  bans: [] as CommunityBanRead[],
  bansFailed: false,
  joinRequests: [] as CommunityJoinRequestRead[],
}));
vi.mock("@/hooks/useAppConfig", () => ({ useAppConfig: () => ({ billing: state.billing }) }));

const mintHandoff = vi.hoisted(() => vi.fn());
const listInvites = vi.hoisted(() => vi.fn());
const createInvite = vi.hoisted(() => vi.fn());
const deleteInvite = vi.hoisted(() => vi.fn());
const listJoinRequests = vi.hoisted(() => vi.fn());
vi.mock("@/api/generated/communities/communities", () => ({
  useListCommunityJoinRequests: (
    communityId: number,
    options?: { query?: { enabled?: boolean } }
  ) => {
    if (options?.query?.enabled !== false) listJoinRequests(communityId);
    return { data: state.joinRequests, isPending: false, isError: false, refetch: vi.fn() };
  },
  createCommunityInvite: createInvite,
  deleteCommunityInvite: deleteInvite,
  useListCommunityInvites: (communityId: number, options?: { query?: { enabled?: boolean } }) => {
    if (options?.query?.enabled !== false) listInvites(communityId);
    return { data: state.invites, isLoading: false, isError: false, refetch: vi.fn() };
  },
  createCommunityBillingHandoff: mintHandoff,
}));

const setApiAccess = vi.hoisted(() => vi.fn());
const liftBan = vi.hoisted(() => vi.fn());
const liftTimeout = vi.hoisted(() => vi.fn());
const answerRequest = vi.hoisted(() => vi.fn());
vi.mock("@/hooks/useUsers", () => ({
  useCommunityBans: () => ({ data: state.bans, isError: state.bansFailed, refetch: vi.fn() }),
  useLiftBan: () => ({ mutate: liftBan, isPending: false }),
  useLiftMemberTimeout: () => ({ mutate: liftTimeout, isPending: false }),
  useTimeOutMember: () => ({ mutate: vi.fn(), isPending: false }),
  useAnswerCommunityJoinRequest: () => ({ mutate: answerRequest, isPending: false }),
  USER_ID_LOOKUP_MAX: 100,
  useUsers: () => ({
    data: {
      items: state.members,
      total_count: state.members.length,
      page: 1,
      page_size: 20,
      has_next: false,
      has_prev: false,
    },
    isLoading: false,
    isError: false,
  }),
  useSetMemberApiAccess: () => ({ mutate: setApiAccess, isPending: false }),
  useUserSearch: () => ({ data: undefined, isFetching: false }),
  useUpdateCommunityMembership: () => ({ mutate: vi.fn() }),
  useSetMemberDisplayName: () => ({ mutate: vi.fn(), isPending: false }),
  useExportCommunityUsersCsv: () => ({ mutate: vi.fn() }),
}));

vi.mock("@/hooks/useCommunityAuthPolicy", () => ({
  useCommunityAuthSettings: () => ({ data: { auth_options: state.authOptions } }),
}));

vi.mock(import("@/hooks/useInitiatives"), async (importOriginal) => ({
  ...(await importOriginal()),
  useCommunityInitiatives: (() => ({
    data: [buildInitiative({ id: 3, name: "Front desk" })],
  })) as never,
}));
vi.mock(import("@/hooks/useInitiativeRoles"), async (importOriginal) => ({
  ...(await importOriginal()),
  useInitiativeRoles: (() => ({
    data: [
      buildInitiativeRole({ id: 40, name: "member", display_name: "Member", is_builtin: true }),
      buildInitiativeRole({ id: 41, display_name: "Shift lead" }),
    ],
  })) as never,
}));

vi.mock("./UnownedContentCard", () => ({
  UnownedContentCard: () => null,
}));

import { UsersPage } from "./UsersPage";

beforeEach(() => {
  state.invites = [];
  state.members = [];
  state.bans = [];
  state.bansFailed = false;
  state.joinRequests = [];
});

// The page's last render, whose reads are waited on before clicking into a
// table row: each read that lands redraws the rows.
let rendered: ReturnType<typeof renderPage>;
const settled = () => waitFor(() => expect(rendered.queryClient.isFetching()).toBe(0));

const setup = (overrides: Partial<CommunityRead>) => {
  const community = buildCommunity({
    role: "superadmin",
    name: "Alpha",
    ...overrides,
  }) as CommunityRead;
  rendered = renderPage(() => <UsersPage />, {
    communities: {
      communities: [community],
      activeCommunityId: community.id,
      activeCommunity: community,
    },
  });
  return community;
};

describe("UsersPage seat cap", () => {
  beforeEach(() => {
    state.billing = null;
    mintHandoff.mockReset();
  });

  it("points a self-hosted community admin at whoever runs the server", async () => {
    setup({ max_users: 2, member_count: 2 });

    expect(
      await screen.findByText(/ask whoever runs this server to raise the limit/i)
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upgrade" })).not.toBeInTheDocument();
  });

  it("names the plan and offers the portal when billing is configured", async () => {
    state.billing = { url: "https://billing.example.com" };
    mintHandoff.mockResolvedValue({ handoff_token: "TOK", expires_in_seconds: 60 });
    const tab = { location: { href: "" }, opener: {} as unknown };
    const openSpy = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
    const community = setup({ id: 42, max_users: 1, member_count: 1, tier_name: "starter" });

    expect(
      await screen.findByText(/The starter plan includes a single seat, and it's taken/i)
    ).toBeInTheDocument();
    expect(screen.queryByText(/ask whoever runs this server/i)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Upgrade" }));

    await waitFor(() => expect(mintHandoff).toHaveBeenCalledWith(community.id));
    await waitFor(() =>
      expect(tab.location.href).toBe("https://billing.example.com/upgrade?lang=en#handoff=TOK")
    );
    openSpy.mockRestore();
  });

  it("falls back to plan-free wording when the community carries no plan name", async () => {
    state.billing = { url: "https://billing.example.com" };
    setup({ max_users: 5, member_count: 5, tier_name: null });

    expect(await screen.findByText(/All 5 seats on your plan are in use/i)).toBeInTheDocument();
  });

  it("says nothing about seats while one is free", async () => {
    setup({ max_users: 5, member_count: 2 });

    await screen.findByRole("button", { name: "Generate invite" });
    expect(screen.queryByText(/seats/i)).not.toBeInTheDocument();
  });
});

describe("UsersPage roles", () => {
  beforeEach(() => {
    state.billing = null;
  });

  it("offers the seat only to somebody already holding it", async () => {
    state.members = [buildUserCommunityMember()];
    const openPicker = async () => {
      await screen.findByRole("combobox", { name: /community role for/i });
      await settled();
      await userEvent.click(screen.getByRole("combobox", { name: /community role for/i }));
    };

    setup({});
    await openPicker();
    expect(await screen.findByRole("option", { name: "Superadmin" })).toBeInTheDocument();

    cleanup();
    setup({ role: "admin" });
    await openPicker();
    // The rung below neither appoints the seat nor takes it away, so it is
    // not on the list it is offered.
    expect(await screen.findByRole("option", { name: "Admin" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Superadmin" })).not.toBeInTheDocument();
  });

  it("names a superadmin's rung to an admin, and leaves changing it to the seat", async () => {
    state.members = [buildUserCommunityMember({ community_role: "superadmin" })];
    setup({ role: "admin" });

    const picker = await screen.findByRole("combobox", { name: /community role for/i });
    expect(picker).toHaveTextContent("Superadmin");
    expect(picker).toBeDisabled();

    cleanup();
    setup({});
    expect(await screen.findByRole("combobox", { name: /community role for/i })).toBeEnabled();
  });
});

const ada = {
  id: 9,
  user: {
    id: 43,
    username: "ada",
    discriminator: 7,
    avatar_url: null,
    status: "active" as const,
  },
  message: "We met at the Thursday read.",
  created_at: new Date().toISOString(),
};

describe("UsersPage invites", () => {
  it("leaves invites and the join queue out for a rung that only reads the roster", async () => {
    state.joinRequests = [ada];
    const community = buildCommunity({ role: "admin" }) as CommunityRead;
    setup({ role: "admin", can: { ...community.can, configure: false } });

    expect(await screen.findByRole("table")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Generate invite" })).not.toBeInTheDocument();
    expect(listInvites).not.toHaveBeenCalled();
    expect(screen.queryByText("Requests to join")).not.toBeInTheDocument();
    expect(listJoinRequests).not.toHaveBeenCalled();
  });

  it("shows a new invite's link once, until the invite is deleted", async () => {
    const community = setup({});
    const invite = {
      id: 7,
      community_id: community.id,
      created_by: null,
      expires_at: null,
      max_uses: 1,
      uses: 0,
      invitee_email: null,
      created_at: new Date().toISOString(),
      guest_days: null,
      grants: [],
    };
    createInvite.mockImplementation(async () => {
      state.invites = [invite];
      return { ...invite, code: "fresh-code" };
    });

    await userEvent.click(await screen.findByRole("button", { name: "Generate invite" }));

    expect(await screen.findByText(/\/invite\/fresh-code$/)).toBeInTheDocument();
    expect(screen.getByText("Invite link")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Delete invite" }));

    await waitFor(() => expect(screen.queryByText(/fresh-code/)).not.toBeInTheDocument());
    expect(deleteInvite).toHaveBeenCalledWith(community.id, 7);
  });

  it("makes an invite for each address, joining the initiatives picked with a role", async () => {
    const user = userEvent.setup();
    state.invites = [
      {
        id: 7,
        community_id: 1,
        created_by: null,
        expires_at: null,
        max_uses: 1,
        uses: 0,
        invitee_email: null,
        created_at: new Date().toISOString(),
        guest_days: null,
        grants: [{ initiative_id: 3, role_id: null }],
      },
    ];
    const community = setup({});
    createInvite.mockReset();
    createInvite
      .mockResolvedValueOnce({ id: 9, code: "ada-code" })
      .mockRejectedValueOnce(new Error("no"))
      .mockResolvedValueOnce({ id: 10, code: "sam-code" });

    expect(await screen.findByText("Joins Front desk as Member")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Advanced invite" }));
    await user.click(screen.getByRole("radio", { name: "Only these email addresses" }));
    const addresses = screen.getByLabelText("Email addresses");
    await user.type(addresses, "ada@example.com, sam");
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Not an email address: sam")).toBeInTheDocument();
    await user.type(addresses, "@example.com");
    await user.click(screen.getByRole("button", { name: "Next" }));

    await user.click(screen.getByLabelText("Initiatives they join"));
    await user.click(await screen.findByRole("option", { name: "Front desk" }));
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("combobox", { name: "Role in Front desk" }));
    await user.click(await screen.findByRole("option", { name: "Shift lead" }));
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(screen.getByRole("button", { name: "Generate 2 invites" }));

    // The second was refused: the wizard stays, to make only that one.
    await user.click(await screen.findByRole("button", { name: "Generate invite" }));

    expect(await screen.findByText(/\/invite\/sam-code$/)).toBeInTheDocument();
    expect(screen.getByText(/\/invite\/ada-code$/)).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    const invited = (email: string) => [
      community.id,
      {
        max_uses: 1,
        expires_at: expect.any(String),
        grants: [{ initiative_id: 3, role_id: 41 }],
        invitee_email: email,
      },
    ];
    expect(createInvite.mock.calls).toEqual([
      invited("ada@example.com"),
      invited("sam@example.com"),
      invited("sam@example.com"),
    ]);
  });

  it("holds an advanced invite to at least one use", async () => {
    const user = userEvent.setup();
    createInvite.mockReset();
    setup({});

    await user.click(await screen.findByRole("button", { name: "Advanced invite" }));
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.clear(screen.getByLabelText("Max uses"));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Generate/ }));

    expect(createInvite).not.toHaveBeenCalled();
  });

  it("leaves guest invites to the Guests tab", async () => {
    state.invites = [
      {
        id: 8,
        community_id: 1,
        created_by: null,
        expires_at: null,
        max_uses: 1,
        uses: 0,
        invitee_email: null,
        created_at: new Date().toISOString(),
        guest_days: 5,
        grants: [],
      },
    ];
    setup({});

    expect(await screen.findByText("No active invites.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete invite" })).not.toBeInTheDocument();
  });
});

describe("UsersPage requests to join", () => {
  it("lists who asked and answers them", async () => {
    state.joinRequests = [ada];
    const community = setup({ role: "admin" });

    expect(await screen.findByText("ada#0007")).toBeInTheDocument();
    expect(screen.getByText("We met at the Thursday read.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Approve/ }));

    expect(answerRequest).toHaveBeenCalledWith(
      { communityId: community.id, requestId: 9, approved: true },
      expect.anything()
    );
  });
});

describe("UsersPage API access", () => {
  const apiSwitch = () => screen.queryByRole("switch", { name: /personal api keys for/i });

  beforeEach(() => {
    state.billing = null;
    state.members = [buildUserCommunityMember({ api_keys_allowed: true })];
    state.authOptions = ["restrictions"];
    setApiAccess.mockReset();
  });

  it("lets the seat turn one member's API access off", async () => {
    const community = setup({});
    const member = state.members[0];

    // The page's reads land and redraw it; click the switch that stays.
    await screen.findByRole("button", { name: "Generate invite" });
    await settled();
    await userEvent.click(screen.getByRole("switch", { name: /personal api keys for/i }));

    expect(setApiAccess).toHaveBeenCalledWith({
      communityId: community.id,
      userId: member.id,
      allowed: false,
    });
  });

  it.each<[string, Partial<CommunityRead>, CommunityAuthOption[]]>([
    ["to an ordinary admin: it is the seat's", { role: "admin" }, ["restrictions"]],
    ["while the community does not hold restrictions", {}, ["providers"]],
  ])("is not offered %s", async (_label, overrides, options) => {
    state.authOptions = options;
    setup(overrides);

    await screen.findByRole("combobox", { name: /community role for/i });
    expect(apiSwitch()).not.toBeInTheDocument();
  });
});

describe("UsersPage custom roles", () => {
  beforeEach(() => {
    state.billing = null;
    state.authOptions = [];
  });

  it("gives a member one of the community's custom roles", async () => {
    state.members = [buildUserCommunityMember({ display_name: "Ada" })];
    const member = state.members[0];
    const assigned: { userId: string; body: unknown }[] = [];
    server.use(
      communityHttp.get("/custom-roles", () =>
        HttpResponse.json({
          items: [{ id: 3, name: "Greeter", base_rung: "member", surfaces: ["invites"] }],
        })
      ),
      communityHttp.put("/custom-roles/holders/:userId", async ({ request, params }) => {
        assigned.push({ userId: String(params.userId), body: await request.json() });
        return new HttpResponse(null, { status: 204 });
      })
    );
    setup({ role: "admin" });

    await screen.findByRole("combobox", { name: /custom role for/i });
    await settled();
    await userEvent.click(screen.getByRole("combobox", { name: /custom role for/i }));
    await userEvent.click(await screen.findByRole("option", { name: "Greeter" }));

    await waitFor(() =>
      expect(assigned).toEqual([{ userId: String(member.id), body: { role_id: 3 } }])
    );
  });
});

describe("UsersPage bans and timeouts", () => {
  beforeEach(() => {
    state.billing = null;
    state.authOptions = [];
    liftBan.mockReset();
    liftTimeout.mockReset();
  });

  it("lists who the community has banned, and lifts a ban", async () => {
    const banned = buildUserSummary({ username: "troll" });
    state.bans = [{ user: banned, banned_at: "2026-11-01T12:00:00Z" }];
    setup({ role: "admin" });

    expect(await screen.findByText("Banned")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Lift ban" }));
    expect(liftBan).toHaveBeenCalledWith({ userId: banned.id });
  });

  it("says so when the bans could not be read, rather than showing none", async () => {
    state.bansFailed = true;
    setup({ role: "admin" });

    expect(await screen.findByText("Banned")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Lift ban" })).not.toBeInTheDocument();
  });

  it("shows a member's timeout and lifts it", async () => {
    state.members = [
      buildUserCommunityMember({ display_name: "Ada", timed_out_until: "2099-01-01T00:00:00Z" }),
    ];
    const member = state.members[0];
    setup({ role: "admin" });

    expect(await screen.findByText(/timed out until/i)).toBeInTheDocument();
    await settled();
    await userEvent.click(screen.getByRole("button", { name: /actions for/i }));
    await userEvent.click(await screen.findByRole("menuitem", { name: "Lift timeout" }));
    expect(liftTimeout).toHaveBeenCalledWith({ userId: member.id });
  });
});
