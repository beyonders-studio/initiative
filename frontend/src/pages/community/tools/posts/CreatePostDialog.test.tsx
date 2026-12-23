import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import {
  buildForm,
  buildFormQuestion,
  buildFormResponse,
  buildFormSection,
  buildFormVersion,
  buildPost,
  buildPropertyDefinition,
  buildTag,
  buildToolLayoutSet,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { definitionsHandler } from "@/__tests__/helpers/handlers/property.handlers";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import { type FormResponseWrite, MetadataType } from "@/api/generated/initiativeAPI.schemas";

import { CreatePostDialog } from "./CreatePostDialog";

vi.mock("@/components/editor/editor", () => ({ Editor: () => null }));

const required = (field: string) => ({
  type: "field" as const,
  props: { field, required: true },
});

describe("CreatePostDialog", () => {
  it("asks for what the posts page requires, and posts nothing until it has it", async () => {
    let sent: Record<string, unknown> | null = null;
    server.use(
      communityHttp.get("/layouts", () =>
        HttpResponse.json(
          buildToolLayoutSet({
            layouts: [
              {
                kind: "post",
                task_type_id: null,
                task_type_name: null,
                definition: { main: [required("tags"), required("property:12")] },
                updated_at: "2026-10-01T12:00:00.000Z",
              },
            ],
          })
        )
      ),
      definitionsHandler([buildPropertyDefinition({ id: 12, name: "Audience", type: "text" })]),
      communityHttp.get("/tags", () =>
        HttpResponse.json({ items: [buildTag({ id: 7, name: "News" })] })
      ),
      communityHttp.post("/posts", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(buildPost({ id: 3 }), { status: 201 });
      })
    );
    renderPage(() => <CreatePostDialog open onOpenChange={() => {}} initiativeId={1} />);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText("Headline"), "Market day");
    const post = screen.getByRole("button", { name: "New Post" });
    const audience = await screen.findByRole("group", { name: "Audience" });
    expect(post).toBeDisabled();
    expect(screen.getByText("Fill in what is required to add it.")).toBeInTheDocument();

    await user.click(within(screen.getByRole("group", { name: "Tags" })).getByRole("combobox"));
    await user.click(await screen.findByRole("option", { name: "News" }));
    expect(post).toBeDisabled();
    await user.type(within(audience).getByRole("textbox"), "Everyone");
    await waitFor(() => expect(post).toBeEnabled());
    await user.click(post);

    await waitFor(() =>
      expect(sent).toEqual(
        expect.objectContaining({
          name: "Market day",
          tag_ids: [7],
          properties: [{ property_id: 12, value: "Everyone" }],
        })
      )
    );
  });

  it("keeps the answers to a required form when they fail, and posts once", async () => {
    let posts = 0;
    const answered: FormResponseWrite[] = [];
    const onOpenChange = vi.fn();
    server.use(
      communityHttp.get("/layouts", () =>
        HttpResponse.json(
          buildToolLayoutSet({
            layouts: [
              {
                kind: "post",
                task_type_id: null,
                task_type_name: null,
                definition: { main: [{ type: "form", props: { form: 7, required: true } }] },
                updated_at: "2026-10-01T12:00:00.000Z",
              },
            ],
          })
        )
      ),
      communityHttp.get("/forms/:formId", () =>
        HttpResponse.json(buildForm({ id: 7, name: "Stall booking", current_version_id: 70 }))
      ),
      communityHttp.get("/forms/:formId/versions/:versionId", () =>
        HttpResponse.json(
          buildFormVersion({
            id: 70,
            form_id: 7,
            sections: [
              buildFormSection({
                questions: [
                  buildFormQuestion({
                    required: true,
                    definition: { id: 701, name: "Stall", type: MetadataType.text },
                  }),
                ],
              }),
            ],
          })
        )
      ),
      communityHttp.post("/posts", () => {
        posts += 1;
        return HttpResponse.json(buildPost({ id: 3 }), { status: 201 });
      }),
      communityHttp.post("/forms/:formId/responses", async ({ request }) => {
        answered.push((await request.json()) as FormResponseWrite);
        return answered.length === 1
          ? HttpResponse.json({ detail: "boom" }, { status: 500 })
          : HttpResponse.json(buildFormResponse({ form_id: 7, form_version_id: 70 }), {
              status: 201,
            });
      })
    );
    renderPage(() => <CreatePostDialog open onOpenChange={onOpenChange} initiativeId={1} />);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText("Headline"), "Market day");
    const form = await screen.findByRole("region", { name: "Stall booking" });
    await user.type(await within(form).findByRole("textbox", { name: "Stall" }), "Corner");
    const post = screen.getByRole("button", { name: "New Post" });
    await waitFor(() => expect(post).toBeEnabled());
    await user.click(post);

    // The answers failed: the dialog stays, with them in it.
    await waitFor(() => expect(answered).toHaveLength(1));
    await waitFor(() => expect(post).toBeEnabled());
    expect(onOpenChange).not.toHaveBeenCalled();
    expect(within(form).getByRole("textbox", { name: "Stall" })).toHaveValue("Corner");

    // Posting again answers about the notice already made.
    await user.click(post);
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(posts).toBe(1);
    expect(answered[1]).toEqual(
      expect.objectContaining({ subject: { kind: "post", id: 3 }, submit: true })
    );
  });
});
