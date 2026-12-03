import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import {
  buildForm,
  buildFormQuestion,
  buildFormResponse,
  buildFormSection,
  buildFormVersion,
  buildPropertyOption,
  buildPropertySummary,
  buildUser,
} from "@/__tests__/factories";
import { communityHttp } from "@/__tests__/helpers/communityHttp";
import { server } from "@/__tests__/helpers/msw-server";
import { renderPage } from "@/__tests__/helpers/render";
import {
  FormAnswersPer,
  type FormResponseWrite,
  type FormVersionRead,
  MetadataType,
} from "@/api/generated/initiativeAPI.schemas";

import { FormFillIn } from "./FormFillIn";

/** A form asking a name, whether a guest is coming, and on a yes, the
 *  guest's name in a section of its own. */
const rsvpForm = () => {
  const name = buildFormQuestion({
    required: true,
    definition: { id: 101, name: "Your name", type: MetadataType.text },
  });
  const guest = buildFormQuestion({
    definition: {
      id: 102,
      name: "Coming with a guest?",
      type: MetadataType.select,
      options: [
        buildPropertyOption({ value: "yes", label: "Yes" }),
        buildPropertyOption({ value: "no", label: "No" }),
      ],
    },
  });
  const guestName = buildFormQuestion({
    required: true,
    definition: { id: 103, name: "Guest's name", type: MetadataType.text },
  });
  const version = buildFormVersion({
    id: 10,
    form_id: 7,
    sections: [
      buildFormSection({ questions: [name, guest] }),
      buildFormSection({
        title: "Your guest",
        show_when: { question: guest.key, options: ["yes"] },
        questions: [guestName],
      }),
    ],
  });
  return { form: buildForm({ id: 7, current_version_id: 10 }), version };
};

const show = ({
  form,
  version,
  earlier = [],
}: {
  form: ReturnType<typeof buildForm>;
  version: FormVersionRead;
  /** Versions before it, read by their own ids. */
  earlier?: FormVersionRead[];
}) => {
  const sent: FormResponseWrite[] = [];
  server.use(
    communityHttp.get("/forms/:formId", () => HttpResponse.json(form)),
    communityHttp.get("/forms/:formId/versions/:versionId", ({ params }) =>
      HttpResponse.json(earlier.find((each) => each.id === Number(params.versionId)) ?? version)
    ),
    communityHttp.post("/forms/:formId/responses", async ({ request }) => {
      const body = (await request.json()) as FormResponseWrite;
      sent.push(body);
      return HttpResponse.json(
        buildFormResponse({ form_id: form.id, form_version_id: version.id }),
        {
          status: 201,
        }
      );
    })
  );
  renderPage(() => <FormFillIn formId={form.id} />, {
    auth: { user: buildUser({ id: 1 }) },
  });
  return sent;
};

describe("FormFillIn", () => {
  it("holds Submit until the required questions it shows are answered", async () => {
    const user = userEvent.setup();
    show(rsvpForm());

    const submit = await screen.findByRole("button", { name: "Submit" });
    expect(submit).toBeDisabled();
    // The guest's section waits for a yes, and so does its required question.
    expect(screen.queryByRole("textbox", { name: "Guest's name" })).not.toBeInTheDocument();

    await user.type(screen.getByRole("textbox", { name: "Your name" }), "Ada");
    expect(submit).toBeEnabled();
  });

  it("shows a section on its answer, and then asks its required questions", async () => {
    const user = userEvent.setup();
    const sent = show(rsvpForm());

    await user.type(await screen.findByRole("textbox", { name: "Your name" }), "Ada");
    const choice = screen.getByRole("group", { name: "Coming with a guest?" });
    await user.click(within(choice).getByRole("button"));
    await user.click(await screen.findByRole("option", { name: /Yes/ }));

    expect(await screen.findByText("Your guest")).toBeInTheDocument();
    const submit = screen.getByRole("button", { name: "Submit" });
    expect(submit).toBeDisabled();

    await user.type(screen.getByRole("textbox", { name: "Guest's name" }), "Grace");
    expect(submit).toBeEnabled();
    await user.click(submit);

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toEqual({
      answers: [
        { property_id: 101, value: "Ada" },
        { property_id: 102, value: "yes" },
        { property_id: 103, value: "Grace" },
      ],
      removed: [],
      submit: true,
    });
  });

  it("shows the reader's answers as their list holds them, read no further", async () => {
    const { form, version } = rsvpForm();
    const mine = buildFormResponse({
      form_id: 7,
      form_version_id: 10,
      answers: [buildPropertySummary({ property_id: 101, name: "Your name", value: "Ada" })],
    });
    let readAlone = 0;
    server.use(
      communityHttp.get("/forms/:formId/responses", () =>
        HttpResponse.json({
          items: [mine],
          total_count: 1,
          page: 1,
          page_size: 50,
          has_next: false,
          has_prev: false,
        })
      ),
      communityHttp.get("/form-responses/:responseId", () => {
        readAlone += 1;
        return HttpResponse.json(mine);
      })
    );
    show({ form: { ...form, my_response: mine }, version });

    expect(await screen.findByText("Ada")).toBeInTheDocument();
    expect(readAlone).toBe(0);
  });

  it("shows an answer to an earlier version that still counts, not a blank new one", async () => {
    // Answered once per person on version 1; version 2 went out without
    // asking again, so that answer still counts.
    const asked = (id: number, name: string) =>
      buildFormSection({
        questions: [buildFormQuestion({ definition: { id, name, type: MetadataType.text } })],
      });
    const first = buildFormVersion({ id: 10, form_id: 7, sections: [asked(101, "Your name")] });
    const second = buildFormVersion({ id: 20, form_id: 7, sections: [asked(201, "Your stall")] });
    const answer = buildFormResponse({
      form_id: 7,
      form_version_id: 10,
      answers: [buildPropertySummary({ property_id: 101, name: "Your name", value: "Ada" })],
    });
    server.use(
      communityHttp.get("/forms/:formId/responses", () =>
        HttpResponse.json({
          items: [answer],
          total_count: 1,
          page: 1,
          page_size: 50,
          has_next: false,
          has_prev: false,
        })
      )
    );
    show({
      form: buildForm({
        id: 7,
        answers_per: FormAnswersPer.person,
        current_version_id: 20,
        my_response: answer,
      }),
      version: second,
      earlier: [first],
    });

    expect(await screen.findByText("Ada")).toBeInTheDocument();
    expect(screen.getByText("Your name")).toBeInTheDocument();
    expect(screen.queryByText("Your stall")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Submit" })).not.toBeInTheDocument();
  });

  it("says plainly when the form has nothing to fill in", async () => {
    show({ form: buildForm({ id: 7, current_version_id: null }), version: buildFormVersion() });
    expect(await screen.findByText("This form has nothing to fill in yet.")).toBeInTheDocument();
  });
});
