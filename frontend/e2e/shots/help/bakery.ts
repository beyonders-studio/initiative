import type { Page } from "@playwright/test";

import { signInAs } from "../signedIn";
import { api } from "./request";

/** Who is in the pictures, by the display name the example gives them. */
export const SAM = "user1@example.com";
export const PRIYA = "user2@example.com";

/** The order the whole example hangs off. */
export const ORDER = "Double the Corner Café order";

interface Named {
  id: number;
  name: string;
}
interface Task {
  id: number;
  title: string;
}

export interface Bakery {
  /** `/c/<community>`, where its API paths and its pages both start. */
  community: string;
  /** `/c/<community>/i/<initiative>`, its pages. */
  wholesale: string;
  ordersId: number;
  orderId: number;
  contactId: number;
  eventUrl: string;
  formId: number;
}

const list = async <T>(page: Page, path: string) =>
  (await api<{ items: T[] }>(page, "GET", path)).items;

/** The next Friday at `hour` UTC, or the day `days` after it, as the API takes it. */
function friday(hour: number, days = 0) {
  const day = new Date();
  day.setUTCDate(day.getUTCDate() + ((5 - day.getUTCDay() + 7) % 7 || 7) + days);
  day.setUTCHours(hour, 0, 0, 0);
  return day.toISOString();
}

const CHOICE = (labels: string[]) =>
  labels.map((label) => ({ value: label.toLowerCase().replace(/\W+/g, "-"), label }));

/** What the cake order form asks. */
const QUESTIONS = [
  { key: "name", name: "Who is it for?", type: "text", required: true },
  {
    key: "size",
    name: "What size?",
    type: "select",
    required: true,
    options: CHOICE(["Serves 8", "Serves 16", "Serves 30"]),
  },
  { key: "day", name: "When do you need it?", type: "date", required: true },
  { key: "writing", name: "What should it say?", type: "text", help: "Check the spelling twice." },
];

/** The orders taken over the phone and typed in. */
const CAKES = [
  {
    name: "Harbor Hall",
    size: "serves-30",
    day: friday(0).slice(0, 10),
    writing: "Thank you, volunteers",
  },
  { name: "Rosa", size: "serves-8", day: friday(0).slice(0, 10), writing: "Happy 70th, Rosa" },
  { name: "Unit 4", size: "serves-16", day: friday(0).slice(0, 10), writing: "Sorry about Kevin" },
];

/**
 * The help center's own example (docs/en/concepts/deciding-what-goes-where.md):
 * the Wholesale initiative of a bakery, with the Corner Café's order in its
 * Orders project. Made once, by the Dungeon Master in the community they own,
 * where they are Sam and Thorn Ironforge is Priya. Leaves `page` signed in as
 * Sam.
 */
export async function openBakery(page: Page): Promise<Bakery> {
  await signInAs(page, SAM);
  const home = (await list<Named>(page, "/communities")).find(
    (one) => one.name === "Midnight Homebrew"
  );
  if (!home) throw new Error("No Midnight Homebrew community");
  const community = `/c/${home.id}`;
  const wholesale = async () =>
    (await list<Named>(page, `${community}/initiatives`)).find((one) => one.name === "Wholesale");
  if (!(await wholesale())) await setUp(page, community);

  const initiative = await wholesale();
  if (!initiative) throw new Error("Wholesale was not made");
  const only = async <T>(path: string) => {
    const [found] = await list<T>(page, `${community}/${path}initiative_id=${initiative.id}`);
    if (!found) throw new Error(`Nothing at ${path}`);
    return found;
  };
  const orders = await only<Named>("projects?");
  const tasks = await list<Task>(page, `${community}/tasks?page_size=100`);
  const calendar = await only<Named>("calendars?");
  const away = (days: number) => new Date(Date.now() + days * 86_400_000).toISOString();
  const event = await only<{ id: number }>(
    `calendar-events?start_after=${away(-365)}&start_before=${away(30)}&`
  );
  return {
    community,
    wholesale: `${community}/i/${initiative.id}`,
    ordersId: orders.id,
    orderId: tasks.find((task) => task.title === ORDER)?.id ?? 0,
    contactId: (await only<Named>("contacts?")).id,
    eventUrl: `${community}/i/${initiative.id}/calendars/${calendar.id}/events/${event.id}`,
    formId: (await only<Named>("forms?")).id,
  };
}

async function setUp(page: Page, community: string) {
  const make = <T = Named>(path: string, body: unknown) =>
    api<T>(page, "POST", `${community}/${path}`, body);

  // Named Wholesale last, so one a failed run left half made is never used.
  const initiative = await make("initiatives", {
    name: `Unfinished ${Date.now()}`,
    description: "The cafés we supply, and what they've ordered.",
    color: "#D97706",
    tools: Object.fromEntries(
      ["project", "calendar", "contact", "form", "file", "wiki"].map((tool) => [tool, true])
    ),
  });
  // The wizard's "See things": members can open every tool it has.
  const roles = `${community}/initiatives/${initiative.id}/roles`;
  const member = (
    await list<{ id: number; name: string; permissions: Record<string, boolean> }>(page, roles)
  ).find((role) => role.name === "member");
  if (!member) throw new Error("Wholesale has no member role");
  const views = Object.keys(member.permissions).filter((key) => key.endsWith("_enabled"));
  await api(page, "PATCH", `${roles}/${member.id}`, {
    permissions: Object.fromEntries(views.map((key) => [key, true])),
  });
  const sam = await api<{ id: number }>(page, "GET", "/me");
  await api(page, "PUT", `/communities${community.slice(2)}/membership/display-name`, {
    display_name: "Sam",
  });
  await signInAs(page, PRIYA);
  const priya = await api<{ id: number }>(page, "GET", "/me");
  await api(page, "PUT", `/communities${community.slice(2)}/membership/display-name`, {
    display_name: "Priya",
  });
  await signInAs(page, SAM);
  await make(`initiatives/${initiative.id}/members`, { user_id: priya.id });

  // What the app's own dialogs start on: everyone in the initiative can view.
  const shared = {
    initiative_id: initiative.id,
    grants: [{ all_initiative_members: true, level: "read" }],
  };
  const orders = await make("projects", {
    name: "Orders",
    icon: "🥖",
    description: "Every wholesale order, from the phone call to the delivery.",
    ...shared,
  });
  const task = (title: string, more: object = {}) =>
    make<Task>("tasks", { title, project_id: orders.id, ...more });
  const statuses = await list<Named & { category: string }>(
    page,
    `${community}/projects/${orders.id}/task-statuses`
  );
  const status = (category: string) =>
    statuses.find((one) => one.category === category)?.id ?? null;
  const order = await task(ORDER, {
    start_date: friday(7, -4),
    description: "They want twice the usual, starting this Friday. At the back door by 7.",
    priority: "high",
    due_date: friday(7),
    assignee_ids: [sam.id],
    checklist: [
      { text: "Tell them the new price", done: true },
      { text: "Change the standing order" },
      { text: "Pack four crates" },
    ],
  });
  await task("Bake 24 extra loaves", {
    start_date: friday(3, -1),
    due_date: friday(5),
    assignee_ids: [priya.id],
    parent_task_id: order.id,
  });
  await task("Send Harbor Hall a quote for the gala", {
    assignee_ids: [sam.id],
    task_status_id: status("in_progress"),
    start_date: friday(9, -5),
    due_date: friday(17, -2),
  });
  await task("Invoice the Riverside Deli", {
    assignee_ids: [sam.id],
    task_status_id: status("done"),
    start_date: friday(9, -7),
    due_date: friday(17, -5),
  });
  await task("Order more delivery crates", {
    priority: "low",
    assignee_ids: [priya.id],
    start_date: friday(9, 3),
    due_date: friday(17, 5),
  });

  const contact = await make("contacts", {
    name: "Corner Café",
    is_organization: true,
    phones: [{ label: "Orders", value: "(555) 010-4417" }],
    emails: [{ label: "Work", value: "orders@cornercafe.example" }],
    addresses: [{ label: "Delivery", value: "18 Mill Street\nRound the back, by the bins" }],
    ...shared,
  });
  const calendar = await make("calendars", {
    name: "Deliveries",
    color: "#0D9488",
    ...shared,
  });
  const event = await make<{ id: number }>("calendar-events", {
    title: "Corner Café delivery",
    location: "18 Mill Street",
    description: "The first double order. Four crates, back door.",
    calendar_id: calendar.id,
    start_at: friday(7),
    end_at: friday(8),
    attendee_ids: [sam.id, priya.id],
  });
  for (const source of [
    { type: "task", id: order.id },
    { type: "calendar_event", id: event.id },
  ]) {
    await make("relationships", {
      source,
      relationship_type: "related_to",
      target: { type: "contact", id: contact.id },
    });
  }

  const form = await make("forms", {
    name: "Cake order",
    description: "Tell us about the cake. We'll call to say it's in the book.",
    ...shared,
    one_per_person: false,
  });
  await api(page, "PUT", `${community}/forms/${form.id}/draft`, {
    sections: [
      {
        key: "cake",
        title: "The cake",
        questions: QUESTIONS.map(({ key, required = false, help = "", ...definition }) => ({
          key,
          required,
          help,
          definition,
        })),
      },
    ],
  });
  await make(`forms/${form.id}/publish`, {});
  const { current_version_id: version } = await api<{ current_version_id: number }>(
    page,
    "GET",
    `${community}/forms/${form.id}`
  );
  const { sections } = await api<{
    sections: { questions: { key: string; definition: { id: number } }[] }[];
  }>(page, "GET", `${community}/forms/${form.id}/versions/${version}`);
  for (const answers of CAKES) {
    await make(`forms/${form.id}/responses`, {
      submit: true,
      answers: sections[0].questions.map(({ key, definition }) => ({
        property_id: definition.id,
        value: answers[key as keyof typeof answers],
      })),
    });
  }

  const say = (content: string, parent?: { id: number }) =>
    make<{ id: number }>("comments", {
      content,
      subject_type: "task",
      subject_id: order.id,
      parent_comment_id: parent?.id,
    });
  await signInAs(page, PRIYA);
  const asked = await say("How many of these are sourdough?");
  await signInAs(page, SAM);
  await say("Twelve. The rest are the soft white rolls.", asked);
  await api(page, "PATCH", `${community}/initiatives/${initiative.id}`, { name: "Wholesale" });
}
