---
icon: lucide/file-up
---

# Bringing work in from another tool

Coming from somewhere else? You don't have to retype four years of tasks by hand. One import window brings in work from another app, or puts back a backup you exported from Initiative.

Importing is a superadmin's job, from the **Data** tab of Community settings, because it can add a lot to a community at once. Everything arrives as something new, and nothing already in your community is changed, so a first attempt you hate costs you one delete.

Bringing a single exported file into one tool, like a spreadsheet of contacts, is a smaller job that lives on that tool's own page (for contacts, see [Contacts](contacts.md)).

## Import a project from another task app

The import reads exports from **Todoist**, **TickTick** and **Vikunja**. Export your work there first; the import window tells you where that app keeps its export.

1. Open **Community settings** and select **Data**.
2. Select **Import…**.
3. Under **Where is this coming from?**, choose the app.
4. Choose your export file, or drop it on the box.
5. In **What to import**, choose the list or project from the file.
6. Type a name in **Name the project**.
7. Choose the **Initiative** it lands in.
8. Select **Start import**.
9. If the window asks **Who are these people here?**, pick who each person in the file is here. Handles that match a member are filled in already; leave one blank and their name stays as plain text.
10. Select **Start import** again.

![The Import window asking where the work is coming from: an Initiative backup, Jira & Confluence, Todoist, TickTick or Vikunja](../images/importing/choose-app.webp#only-light)
![The Import window asking where the work is coming from: an Initiative backup, Jira & Confluence, Todoist, TickTick or Vikunja](../images/importing/choose-app.dark.webp#only-dark)

The import runs in the background, so you can close the window. You get a notification when it's done, and the report stays on the **Data** tab. Each list or project arrives as a new project with its dates, priorities, tags, assignees, subtasks, checklists, comments and when things were finished. Its own sections or lists become your statuses, so nothing has to be mapped onto columns by hand. Anyone assigned or named in it is added to the initiative, if you manage it, and gets access to what came in.

!!! note "Todoist leaves out what you finished"
    Todoist's export holds outstanding work only, so completed tasks won't come across. The import window says so before you upload, rather than after.

### If your app isn't on the list

A plain list of tasks can still save you some typing. Paste it into one task's checklist and each line becomes its own item, then [make the ones that matter into tasks](projects-and-tasks.md#subtasks). For a long list, somebody comfortable with scripts can add the tasks through the [API](../account/api-keys-and-integrations.md).

If the words here are different from the ones you're used to, the glossary has [what each one is called in Initiative](../reference/glossary.md#words-from-other-apps).

## Import from Jira and Confluence

Jira and Confluence have no file to drop in, so the import reads your Atlassian site directly: Jira projects, Confluence spaces, or both in one go. You'll need an API token from your Atlassian account; the import window links to where you make one.

1. Open **Community settings** and select **Data**.
2. Select **Import…**.
3. Choose **Jira & Confluence**.
4. Type your **Site address**, **Your Atlassian email** and **API token**.
5. Select **Connect**.
6. Tick the **Projects** and **Spaces** to bring over.
7. Choose the initiative they land in. Only initiatives you can add all of it to are listed.
8. Tick **Bring comments** and **Bring attachments** if you want them.
9. Select **Start reading**.
10. Wait while it reads. A big project takes a few minutes, and you can close the window: opening the import again picks up where it was.
11. Check what it found. Nothing has been written yet. Untick any Jira fields you don't want added as properties.
12. Select **Next**. If nobody in it needs matching, the button says **Start import** instead, and selecting it finishes the job.
13. Under **Who are these people here?**, check who each person is here. Somebody who's in both Jira and Confluence is asked about once.
14. Select **Start import**.

The token is used only to read what you picked, and it's deleted as soon as it's been read. The review lists everything coming across, and just as plainly, anything that won't: a project the token can't read, a sprint that never started, the macro somebody installed in 2017 and never mentioned again.

**Each Jira project** becomes a new project here, with its columns, sub-tasks under their parents, and its fields as the project's own **Properties**. Links between issues come too, and an issue that waits on another in Jira waits on it here. Each sprint becomes an event on a calendar named after its board, so an initiative without calendars gets everything except the sprints, and the review says so first. Pictures sit where the issue showed them, and other attached files land in Files, attached to their task.

**Each Confluence space** becomes a [wiki](wikis.md) with its page tree kept as it was: the home page is the home page, children sit under their parents, and labels become tags. A folder, or a parent page that only ever existed to hold its children, becomes a page listing what's inside it. Links between pages point at the imported pages. Panels become callouts, status lozenges become statuses in their own colors, and a decision log becomes a checklist ticked where things were decided. Text and table cells keep their colors, columns their widths, and Mermaid diagrams stay diagrams. Pictures sit where the page showed them, captions and all, and other attached files land in Files, in the wiki under the page they were attached to, so the spreadsheet everyone was told to "just check the attachment" for is one click away. Comments come too, footer and inline, with replies under what they answer; an inline comment marked resolved stays behind. Attachments need Files switched on in the initiative.

Bring a project and its space over together and they arrive joined up. A page that mentions an issue points at the task it became, with a [smart chip](mentions-and-links.md) showing that task's status as it is today. An issue that links to a page points at the wiki page. A page that mentions an issue from an earlier Jira import is joined up too.

### Import a Confluence space from an HTML export

No token to hand, or a Confluence your server can't reach, like one on the office network? Export the space instead. In Confluence, that's **Space settings**, **Export space**, **HTML**.

1. Open **Community settings** and select **Data**.
2. Select **Import…**.
3. Choose **Jira & Confluence**.
4. Select **Have an HTML export of a Confluence space instead? Upload it**.
5. Choose the export .zip.
6. Choose the **Initiative** it lands in.
7. Tick **Bring attachments** if you want them.
8. Select **Start reading**.
9. Carry on from checking what it found, as above.

It's read the same way and you get the same review, though comments stay behind, and people are matched by the names the export prints.

## Import from Asana

Asana has no export that holds everything, so the import reads your workspace directly, from the portfolio down to the status update somebody posted at 11 p.m. the night before the launch. You'll need a personal access token from Asana's developer console; the import window links to where you make one.

1. Open **Community settings** and select **Data**.
2. Select **Import…**.
3. Choose **Asana**.
4. Paste your **Personal access token**.
5. Select **Connect**.
6. If your token reaches more than one workspace, choose the **Workspace**.
7. Tick the **Portfolios you own** and **Projects** to bring over.
8. Choose the initiative the projects you ticked on their own land in.
9. Tick **Bring comments** and **Bring attachments** if you want them.
10. Select **Start reading**.
11. Wait while it reads, then check what it found. Nothing has been written yet. Untick any fields you don't want added.
12. Select **Next**. If nobody in it needs matching, the button says **Start import** instead, and selecting it finishes the job.
13. Under **Who are these people here?**, check who each person is here.
14. Select **Start import**.

As with Jira, the token is used only to read what you picked, and it's deleted as soon as it's been read. The review lists what won't come across too: time logged entry by entry (the total does come), followers, likes, formula fields, and whatever somebody already answered on an approval task.

**Each portfolio** becomes a new initiative under its name, and so does any portfolio inside it. Portfolios are offered to superadmins only, since each one makes an initiative, and only the ones you own in Asana, which are the ones Asana lists for your token. The portfolio's fields become [tags](tags.md) holding each project's value, and its status updates become posts.

**Each project** becomes a project with its dates and description, archived if it was archived in Asana. Its status (On track, At risk and the rest) is the project's own **Status** property, and each status update is a post on it, by whoever wrote it. When its sections are the stages of the work, like To do, Doing and Done, they become its statuses. When they're something else, like Design and Marketing or Week 1 and Week 2, each task keeps its section in a **Section** property and the project's views start grouped by it. Either way, a task ticked done in Asana arrives done.

Tasks keep their assignees, dates, tags, comments and attachments, with subtasks under their parents and the project's fields as its **Properties**. Time tracked arrives as each task's total in hours. A task that waits on another waits on it here, in the same way. A milestone comes in as a Milestone task, and an approval task asks whoever it was assigned to in Asana to approve it. A task in several projects lives in the first one you ticked and shows in the others' lists.

**Each goal** becomes a Progress widget on a **Goals** dashboard in the initiative its work landed in, with the goal's target and due date as its **Target** and **Target date**. A goal Asana measures by its tasks counts them here, and one somebody updates by hand gets its latest number [written in](dashboards.md).

## Put back an Initiative backup

A backup is the file Initiative makes when you export a community or an initiative as an **Importable backup** (see [Export the whole community](running-a-community.md#export-the-whole-community)). It works on this server or another one, as long as it was made on Initiative 0.78 or later: an older one restores on 0.78 first, and a backup made there then restores here.

1. Open **Community settings** and select **Data**.
2. Select **Import…**.
3. Choose **Initiative backup**.
4. Choose the backup's .zip file.
5. Check what's in it, then select **Upload backup**.
6. Read **Review what will be imported**: each initiative in the backup and the name it will arrive under.
7. Under **Plug-ins it used**, untick any plug-in you don't want installed here.
8. If the button says **Next**, select it and check who each person in the backup is here.
9. Select **Start import**.

Every initiative in the backup is created fresh, beside what you already have; nothing existing is changed. The import runs in the background, and the report says how many things came across, which failed and which were skipped.

What comes back with each item:

- **Who can open it.** Each item is shared as it was: with the same people, the same initiative roles, or everyone in the initiative. Each person is the one you chose for them in step 8, or someone here with the same handle; anyone else, and any role the initiative doesn't have, is left off. Nobody gets access they didn't have. Sharing with plug-ins isn't restored; share with a plug-in here again if it needs the item.
- **Who wrote it and when**, what was said on it and the reactions to it, the links between items, and whether it was archived. A person you matched in the people step gets their own posts, comments and reactions back. Anyone else's comments show their name from the backup.
- **The initiative's members and roles**, with when each person joined, for everyone you matched in step 8 or who has the same handle here.
- **The community's own calendars, contacts and dashboards**, if this community has the plug-ins that hold them.
- **What its plug-ins kept**: a tool plug-in's things, the values a plug-in put on tasks and other items, and where each plug-in was placed and what each role could do with it, in the initiatives the import makes.
- **The community's tags**, in their colours, used or not. A tag this community already has keeps its own colour.

Your community's own settings stay as they are: its name, description, pictures, who may join and its sign-in rules. Its members and roles aren't changed either.

### The plug-ins a backup used

The review lists every plug-in the backup used. A plug-in this community already has is ticked and grayed out: what it kept goes back into it, and its own settings stay as they are. Any other plug-in is ticked whenever this community's marketplace offers it, and installing it works just like installing it from the marketplace, so one your community's plan doesn't include is skipped and the report says why. A plug-in the marketplace doesn't offer here can't be ticked, and the reason sits beside its name.

Untick a plug-in and it isn't installed, so whatever it kept is left out of the import and listed as skipped in the report.

A plug-in comes back the way the marketplace installs one, with nothing connected. A backup carries no passwords or keys, so connect it again in its settings, and grant it what it asks for there.

A plug-in from the Initiative project that keeps its data on its own service, such as Hoard, put that data in the backup. Once the import finishes, Initiative hands it back to the plug-in, which writes it into this community. The report lists each of these plug-ins as waiting until the plug-in says it's restored. If it hasn't within a day, it's listed as failed. A plug-in from another publisher keeps its data on that publisher's service, so a backup holds what it kept in Initiative and nothing more.
