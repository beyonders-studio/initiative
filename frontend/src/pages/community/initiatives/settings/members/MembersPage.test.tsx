/**
 * The door into an initiative, which lives with the roster it fills:
 * `/settings/members` is where a manager sets who may join and how, sees who
 * has asked, and manages who is already in.
 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  buildCommunity,
  buildForm,
  buildFormQuestion,
  buildFormResponse,
  buildFormSection,
  buildFormVersion,
  buildInitiative,
  buildInitiativeJoinRequest,
  buildInitiativeMember,
  buildInitiativeRole,
  buildPage,
  buildPropertySummary,
  buildUser,
  buildUserSummary,
  initiativeCan,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import {
  type InitiativeMemberRead,
  type InitiativeRead,
  MetadataType,
} from "@/api/generated/initiativeAPI.schemas";
import { queryClient } from "@/lib/queryClient";

vi.mock("@/lib/mascotToast", () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}));

import { toast } from "@/lib/mascotToast";

import { MembersPage } from "./MembersPage";

const INITIATIVE_ID = 7;
const MANAGER_ID = 42;

/** The auto-join switch, when the reader is offered one at all. */
const AUTO_JOIN_LABEL = "Add every new community member automatically";
const autoJoinSwitch = () => screen.queryByLabelText(AUTO_JOIN_LABEL);

/** Records what each PATCH actually sent, so a save can be read field by field.
 *  `members` is the roster page the table reads beside the row. */
function stubInitiative(
  {
    members = [],
    ...overrides
  }: Partial<InitiativeRead> & { members?: InitiativeMemberRead[] } = {},
  patchFails?: [number, string]
) {
  const patches: unknown[] = [];
  server.use(
    communityHttp.get("/initiatives/:id/members", () => HttpResponse.json(buildPage(members))),
    communityHttp.get("/initiatives/:id", () =>
      HttpResponse.json(
        buildInitiative({
          id: INITIATIVE_ID,
          name: "Apollo",
          // Everyone these tests sign in as manages it: an admin, or a member
          // holding the manager role.
          can: initiativeCan({ manage: true }),
          ...overrides,
        })
      )
    ),
    communityHttp.get("/initiatives/:id/roles", () => HttpResponse.json([])),
    communityHttp.patch("/initiatives/:id", async ({ request }) => {
      const body = await request.json();
      patches.push(body);
      if (patchFails) {
        const [status, detail] = patchFails;
        return HttpResponse.json({ detail }, { status });
      }
      return HttpResponse.json(buildInitiative({ id: INITIATIVE_ID, name: "Apollo" }));
    })
  );
  return patches;
}

/** A membership that makes the signed-in user a manager of the initiative —
 *  the standing that reaches these settings without being a community admin. */
const managerMembership = () =>
  buildInitiativeMember({ user: buildUserSummary({ id: MANAGER_ID }), is_manager: true });

/** `appClient` mounts against the app's own query client — the one the
 *  invalidation helpers address — so a re-read after an answer is observable. */
const renderMembers = (role: "admin" | "member" = "admin", { appClient = false } = {}) =>
  renderPage(MembersPage, {
    auth: { user: buildUser({ id: MANAGER_ID }) },
    communities: { activeCommunityId: 1, activeCommunity: buildCommunity({ id: 1, role }) },
    initialRoute: "/c/$communityId/i/$initiativeId/settings/members",
    routeParams: { communityId: "1", initiativeId: String(INITIATIVE_ID) },
    ...(appClient ? { queryClient } : {}),
  });

beforeEach(() => {
  vi.clearAllMocks();
  queryClient.clear();
});

describe("MembersPage", () => {
  it("puts joining above the roster it fills, offering every way in and showing the current one", async () => {
    stubInitiative({ join_policy: "request" });

    renderMembers();

    // Both on one screen, the door first.
    const joining = await screen.findByText("Joining");
    const members = screen.getByText("Members");
    expect(joining.compareDocumentPosition(members)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(await screen.findByRole("radio", { name: /By request/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: /Invite only/ })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Anyone can join/ })).toBeInTheDocument();
  });

  it.each([
    [/Anyone can join/, "open"],
    [/By request/, "request"],
  ])("saves the chosen policy %s on its own, touching no other field", async (radio, policy) => {
    const patches = stubInitiative();

    renderMembers();

    await userEvent.click(await screen.findByRole("radio", { name: radio }));

    await waitFor(() => expect(patches).toHaveLength(1));
    expect(patches[0]).toEqual({ join_policy: policy });
  });

  it("finds someone to add by searching the community, and seats an admin as moderator", async () => {
    stubInitiative({ members: [managerMembership()] });
    const searches: (string | null)[] = [];
    const added: unknown[] = [];
    // Bo is in the community and already in the initiative, which the picker
    // asks of the initiative by id rather than reading its whole roster.
    const lookedUp: string[][] = [];
    server.use(
      communityHttp.get("/initiatives/:id/members/search", ({ request }) => {
        const ids = new URL(request.url).searchParams.getAll("user_id");
        lookedUp.push(ids);
        return HttpResponse.json(
          buildPage(
            ids.includes("56") ? [buildUserSummary({ id: 56, display_name: "Bo Member" })] : []
          )
        );
      }),
      communityHttp.get("/initiatives/:id/roles", () =>
        HttpResponse.json([
          buildInitiativeRole({ id: 20, name: "member", display_name: "Member" }),
          buildInitiativeRole({
            id: 21,
            name: "moderator",
            display_name: "Moderator",
            is_manager: true,
          }),
        ])
      ),
      communityHttp.get("/users/search", ({ request }) => {
        searches.push(new URL(request.url).searchParams.get("search"));
        return HttpResponse.json(
          buildPage([
            buildUserSummary({ id: 55, display_name: "Ada Admin", community_role: "admin" }),
            buildUserSummary({ id: 56, display_name: "Bo Member" }),
          ])
        );
      }),
      communityHttp.post("/initiatives/:id/members", async ({ request }) => {
        added.push(await request.json());
        return HttpResponse.json(buildInitiative({ id: INITIATIVE_ID }));
      })
    );

    renderMembers();

    await userEvent.click(await screen.findByRole("combobox", { name: "Select user" }));
    await userEvent.type(screen.getByPlaceholderText("Search"), "ada");
    // The community is asked for what was typed, once the picker's debounce
    // has let it through.
    await waitFor(() => expect(searches).toContain("ada"));
    await waitFor(() => expect(lookedUp).toContainEqual(["55", "56"]));
    await waitFor(() =>
      expect(screen.queryByRole("option", { name: "Bo Member" })).not.toBeInTheDocument()
    );
    await userEvent.click(await screen.findByRole("option", { name: "Ada Admin" }));
    await userEvent.click(screen.getByRole("button", { name: "Add member" }));

    // Its admin lands on the moderator role whatever the role select held.
    await waitFor(() => expect(added).toEqual([{ user_id: 55, role_id: 21 }]));
  });

  describe("join form", () => {
    const communityForms = () =>
      server.use(
        communityHttp.get("/forms/", () =>
          HttpResponse.json(buildPage([buildForm({ id: 3, name: "Crew application" })]))
        )
      );

    it("asks one of the community's forms of anyone joining", async () => {
      const patches = stubInitiative({ join_policy: "request" });
      communityForms();
      const user = userEvent.setup();

      renderMembers();

      await user.click(await screen.findByRole("combobox", { name: "Join form" }));
      await user.click(await screen.findByRole("option", { name: "Crew application" }));

      await waitFor(() => expect(patches).toEqual([{ join_form_id: 3 }]));
    });

    it("keeps auto-join off while joining asks a form, and says why", async () => {
      stubInitiative({ join_policy: "open", join_form_id: 3 });
      communityForms();

      renderMembers();

      await screen.findByRole("combobox", { name: "Join form" });
      expect(autoJoinSwitch()).toBeDisabled();
      expect(screen.getByText(/auto-join asks nothing/)).toBeVisible();
    });
  });

  /**
   * Auto-join enrols every future community member on arrival. It is a community
   * admin's decision, and the server holds it to a single pair — auto-join with
   * "anyone can join" — so the interesting cases are all about who is offered
   * it, and about never assembling a combination the server would refuse.
   */
  describe("auto-join", () => {
    it("offers the switch to a community admin on an open initiative", async () => {
      stubInitiative({ join_policy: "open" });

      renderMembers();

      expect(await screen.findByLabelText(AUTO_JOIN_LABEL)).toBeEnabled();
      // People already in the community are not swept in.
      expect(screen.getByText(/People already in the community are not added/)).toBeVisible();
    });

    it.each([
      ["private", /Invite only/],
      ["request", /By request/],
    ] as const)(
      "will not let a %s initiative enrol anyone, and says why",
      async (policy, radio) => {
        stubInitiative({ join_policy: policy });

        renderMembers();

        await screen.findByRole("radio", { name: radio });
        expect(autoJoinSwitch()).toBeDisabled();
        expect(screen.getByText(/needs the “Anyone can join” policy/)).toBeVisible();
      }
    );

    it("is not offered to a manager who is not a community admin", async () => {
      stubInitiative({ join_policy: "open", members: [managerMembership()] });

      // A manager reaches these settings and may set the policy — but the
      // server refuses `auto_join` from them, so the switch is simply absent.
      renderMembers("member");

      expect(await screen.findByRole("radio", { name: /Anyone can join/ })).toBeInTheDocument();
      expect(autoJoinSwitch()).not.toBeInTheDocument();
    });

    it.each([false, true])(
      "flips the switch from %s on its own, touching no other field",
      async (was) => {
        const patches = stubInitiative({ join_policy: "open", auto_join: was });

        renderMembers();

        const autoJoin = await screen.findByLabelText(AUTO_JOIN_LABEL);
        expect(autoJoin).toHaveAttribute("aria-checked", String(was));
        await userEvent.click(autoJoin);

        await waitFor(() => expect(patches).toHaveLength(1));
        expect(patches[0]).toEqual({ auto_join: !was });
      }
    );

    it("closing the initiative clears auto-join in the same save", async () => {
      const patches = stubInitiative({ join_policy: "open", auto_join: true });

      renderMembers();

      await userEvent.click(await screen.findByRole("radio", { name: /Invite only/ }));

      // Sent as one request rather than a policy change the server would refuse.
      await waitFor(() => expect(patches).toHaveLength(1));
      expect(patches[0]).toEqual({ join_policy: "private", auto_join: false });
      await waitFor(() =>
        expect(toast.info).toHaveBeenCalledWith(
          "Auto-join is off — it is only available while anyone can join."
        )
      );
    });

    it("locks the closed policies for a manager who cannot clear auto-join", async () => {
      stubInitiative({ join_policy: "open", auto_join: true, members: [managerMembership()] });

      renderMembers("member");

      expect(await screen.findByRole("radio", { name: /Anyone can join/ })).toBeEnabled();
      expect(screen.getByRole("radio", { name: /Invite only/ })).toBeDisabled();
      expect(screen.getByRole("radio", { name: /By request/ })).toBeDisabled();
      expect(screen.getByText(/Ask an admin to turn auto-join off/)).toBeVisible();
    });

    it.each([
      [403, "INITIATIVE_AUTO_JOIN_ADMIN_ONLY", "Only community admins can change auto-join"],
      [
        400,
        "INITIATIVE_AUTO_JOIN_REQUIRES_OPEN",
        "Auto-join is only available for initiatives anyone can join",
      ],
    ])(
      "reports the server's %s refusal %s in the reader's words",
      async (status, detail, message) => {
        stubInitiative({ join_policy: "open" }, [status, detail]);

        renderMembers();

        await userEvent.click(await screen.findByLabelText(AUTO_JOIN_LABEL));

        await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message));
      }
    );
  });

  describe("requests to join", () => {
    const ada = buildUserSummary({ id: 43, display_name: "Ada Lovelace" });

    /** One request waiting until it is answered, and a record of the answers. */
    function stubQueue() {
      const answered: string[] = [];
      server.use(
        communityHttp.get("/initiatives/:id/join-requests", () =>
          HttpResponse.json(
            answered.length ? [] : [buildInitiativeJoinRequest({ id: 11, user: ada })]
          )
        ),
        ...(["approve", "deny"] as const).map((verb) =>
          communityHttp.post(`/initiatives/:id/join-requests/:requestId/${verb}`, ({ params }) => {
            answered.push(`${verb}:${params.requestId}`);
            return HttpResponse.json(
              buildInitiativeJoinRequest({
                id: 11,
                user: ada,
                status: verb === "approve" ? "approved" : "denied",
              })
            );
          })
        )
      );
      return answered;
    }

    it("approves a request, says who joined, and drops the row", async () => {
      stubInitiative();
      const answered = stubQueue();

      renderMembers("admin", { appClient: true });
      expect(await screen.findByText("Requests to join")).toBeInTheDocument();
      await userEvent.click(await screen.findByRole("button", { name: /Approve/ }));

      await waitFor(() => expect(answered).toEqual(["approve:11"]));
      expect(toast.success).toHaveBeenCalledWith("Ada Lovelace joined the initiative.");
      await waitFor(() => expect(screen.queryByText("Ada Lovelace")).not.toBeInTheDocument());
    });

    it("gives a role that answers requests the queue alone, with the answers to the form they asked on", async () => {
      // A member who manages nothing here, whose role answers its requests.
      // The request was answered on form 3; joining asks another form now.
      stubInitiative({
        can: initiativeCan({ manage: false, answer_join_requests: true }),
        join_form_id: 9,
      });
      const question = buildFormQuestion({
        definition: { id: 601, name: "Why join?", type: MetadataType.text },
      });
      server.use(
        communityHttp.get("/initiatives/:id/join-requests", () =>
          HttpResponse.json([
            buildInitiativeJoinRequest({
              id: 11,
              user: ada,
              response_id: 90,
              response_form_id: 3,
            }),
          ])
        ),
        communityHttp.get("/forms/:formId/responses/:responseId", ({ params }) =>
          params.formId !== "3"
            ? HttpResponse.json({ detail: "FORM_RESPONSE_NOT_FOUND" }, { status: 404 })
            : HttpResponse.json(
                buildFormResponse({
                  id: 90,
                  form_id: 3,
                  form_version_id: 30,
                  answers: [
                    buildPropertySummary({
                      property_id: 601,
                      type: MetadataType.text,
                      value: "To build things",
                    }),
                  ],
                })
              )
        ),
        communityHttp.get("/forms/:formId/versions/:versionId", () =>
          HttpResponse.json(
            buildFormVersion({
              id: 30,
              form_id: 3,
              sections: [buildFormSection({ questions: [question] })],
            })
          )
        )
      );

      renderMembers("member");

      expect(await screen.findByText("To build things")).toBeInTheDocument();
      expect(screen.getByText("Why join?")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Approve/ })).toBeEnabled();
      expect(screen.getByRole("button", { name: /Deny/ })).toBeEnabled();
      // Nothing else of the initiative's settings is theirs.
      expect(screen.queryByText("Joining")).not.toBeInTheDocument();
    });

    it("denies a request without letting anyone in", async () => {
      stubInitiative();
      const answered = stubQueue();

      renderMembers();
      await userEvent.click(await screen.findByRole("button", { name: /Deny/ }));

      await waitFor(() => expect(answered).toEqual(["deny:11"]));
      expect(toast.success).toHaveBeenCalledWith("Ada Lovelace's request was denied.");
    });
  });
});
