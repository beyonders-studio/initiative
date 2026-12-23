---
icon: lucide/clipboard-list
---

# Forms

**Forms** asks people for something and keeps their answers: a request from someone outside the team, a sign-up for the bake sale, a sign-off before the newsletter goes to print.

Right now that's probably an email thread, a shared spreadsheet three people edited at once, and the one volunteer who answered in a text message at 11:40 at night. A form puts every answer in one place, shaped the same way, with the question it answered.

You build a form from questions, publish it, and people fill it in. Each person's answers are a **response**.

## Turn on forms

Forms are off in a new initiative. An initiative manager switches them on:

1. Open **Initiative settings**.
2. On the **Details** tab, find **Tools**.
3. Turn on **Forms**.

A **Forms** tab appears in the initiative. Turning it off later hides the forms without deleting anything.

## Add a form

Adding forms takes a role in the initiative that can create them. If you don't see **New form**, ask an initiative manager.

1. Open the initiative's **Forms** tab.
2. Select **New form**.
3. Type the **Name**.
4. Optional: write an **Introduction**, shown above the questions.
5. Select **New form**.

The form opens with nothing to fill in yet. Select **Write the questions** to start, and take your time: nobody can fill it in until you publish it.

## Write the questions

Everything here happens on the form's **Edit** tab, and your changes save as you go.

1. Select **Add question**.
2. Type the **Question**, like "Which night works for you?"
3. Pick its **Type**, which is the kind of answer it takes: text, a number, a date, a choice, a person, a file, a signature, and every other kind of field the app has.
4. For a choice, add its options.
5. Optional: write **Help text**, shown under the question.
6. Turn on **Required** if people have to answer it.

![A form's Edit tab: a text question, then a choice with three options](../images/forms/questions.webp#only-light)
![A form's Edit tab: a text question, then a choice with three options](../images/forms/questions.dark.webp#only-dark)

Drag a question to move it. **Duplicate** copies it, and **Delete** removes it.

A file question needs an initiative to keep the file in, so the community's own forms don't offer one.

### Group questions into sections

1. Select **Add section**.
2. Give it a **Section title**, and a description if it helps.
3. Add its questions.

### Show a section only on certain answers

A section can wait for an answer: the catering questions show up only for people who said they want catering.

1. In the section, open **Show this section when**.
2. Pick a choice question from an earlier section.
3. Pick the answers that show it.

A hidden section's required questions aren't required, so nobody gets stuck on questions they never saw.

## Publish the form

People fill in the version you publish, and nothing you change afterward touches the answers already given.

1. On the **Edit** tab, select **Publish**.
2. Optional: tick **Ask people who answered earlier versions to answer again**.
3. Select **Publish**.

The first publish is version 1. From then on, changing a question starts a new draft, and the next publish is version 2. Each response stays with the wording it answered, so a question you rewrote in April doesn't make March's answers look strange.

Asking people again makes earlier answers stop counting wherever the form is needed. Their responses stay where they are, marked **No longer counts**.

Changed your mind about a draft? **Discard changes** puts the form back to its published version.

## Choose how the form takes answers

These sit at the top of the **Edit** tab, under **How it takes answers**.

| Setting | What it does |
|---|---|
| **One response per person** | Each person answers each version once. Off, people can answer as many times as they like. |
| **People can edit after submitting** | People can change their own answers after they submit them. Off, a submitted response stays as it is unless someone who can edit the form sends it back. |
| **Answers** | **For each item**: each task, event or initiative that needs this form gets its own answers. **Once per person**: people answer once, and it counts everywhere this form is needed. |

**Answers** only matters where something needs the form, which the sections further down cover.

## Fill in a form

1. Open the form. Its **Fill in** tab is the first one.
2. Answer the questions.
3. Select **Save draft** to finish later, or **Submit** when you're done.

![A cake order form partly filled in, with a name typed and a size chosen](../images/forms/fill-in.webp#only-light)
![A cake order form partly filled in, with a name typed and a size chosen](../images/forms/fill-in.dark.webp#only-dark)

**Submit** waits until every required question is answered, and says how many are left. Once you've submitted, your answers show on the **Fill in** tab. **Edit** appears there when the form lets people edit after submitting, and **Answer again** when it takes more than one response from each person.

Each person sees only their own responses. Whoever can edit the form sees all of them.

## Read the answers

Everything below takes edit access to the form.

- **Responses** is a table of every response, one column per question, with who answered, the version, and whether it's a **Draft**, **Submitted**, **No longer counts** or **Archived**. Pick another **Version** to see its answers under its own wording. Select a response to open it.
- **Summary** counts how each question was answered: a bar for each option of a choice, a tick box or a scale, and how many people answered the rest.

![The Responses tab, with a row for each cake order and a column for each question](../images/forms/responses.webp#only-light)
![The Responses tab, with a row for each cake order and a column for each question](../images/forms/responses.dark.webp#only-dark)

### Send a response back to be corrected

Somebody typed the wrong date? Send it back and they can fix it.

1. Open the response.
2. Select **Send back to correct**.

It goes back to them as a draft, and they submit it again once it's right.

### Put a response away when it's handled

When a request has been dealt with, archive it so the table shows only what's still waiting. Open the response and select **Archive**. Nobody can change an archived response, and **Unarchive** brings it back.

### Turn a response into work

A request usually becomes a task or an event. Make the task, then [link](mentions-and-links.md#relations) it to the response, so whoever opens either one can find the other.

## Look back at earlier versions

The **Versions** tab lists every published version, newest first, with who published it, when, and how many responses it has.

- **Open** shows a version's questions as they were asked.
- **Edit from this version** starts a new draft from an older version's questions, for when version 3 was a mistake and version 2 was fine.

## Keep forms for the whole community

Some forms belong to one team. Others are for everyone: the request form for the club's game nights, the form a team you're not in uses to take requests.

Those go in the community's own forms, from the **Community forms** plug-in, which a community admin adds from the [marketplace](plugins-and-marketplace.md). It shows up in the sidebar's **Plug-ins** section.

- **Everyone in the community can fill them in.** Each form's sharing can narrow that.
- **Admins add them**, along with anyone given the **Community forms** job in a [custom role](communities.md).
- **Whoever is given edit access to a community form reads every response to it**, which is how a team handles requests from people outside it.

## Ask a form before people join an initiative

An initiative's managers can ask a form of everyone who joins it, or asks to join. It has to be one of the [community's own forms](#keep-forms-for-the-whole-community), since the people answering aren't in the initiative yet.

1. Open **Initiative settings**.
2. Open the **Members** tab.
3. Under **Joining**, pick the **Join form**.

Joining, or asking to join, then opens the form first, and goes ahead once it's submitted. Somebody who already answered it isn't asked again. **Add every new community member automatically** asks nobody anything, so it can't be on beside a join form.

### Let someone else answer join requests

The initiative's managers answer its join requests. To share the job, give a role the **Answer join requests** permission:

1. Open **Initiative settings**.
2. Open the **Roles** tab.
3. On the role, turn on **Answer join requests**.

People in that role see who's waiting under **Members**, with **Their answers** to the join form, and approve or deny them. Approving makes the person an ordinary member and nothing more.

## Ask everyone who joins the community a form

A community can ask an entry form of every newcomer: the club rules to agree to, how they heard about you, which nights they can make. This takes the **Members** job, which admins have. The entry form has to be one of the [community's own forms](#keep-forms-for-the-whole-community), published, and shared with everyone in the community.

1. Open **Community Settings**.
2. Open **Users**.
3. Under **Entry form**, pick the **Form**.
4. Set the **Time to answer**, in hours.

A newcomer sees the form before anything else, with the time they have to answer. Someone who hasn't answered when their time is up is removed from the community, the same way an admin removes someone, and can join again and answer. Members already in the community when you set the form are never asked, so turning it on doesn't put anybody on a clock.

## Ask a form before people RSVP

Most events only need the RSVP, but the sign-up for the pottery class might need a waiver first.

1. Open the event.
2. In **Connections**, select **Add link**.
3. Find the form.
4. Pick **is blocked by** and select **Add link**.

Anyone answering **Accepted** or **Tentative** fills in the form first. **Declined** never asks. The form's **Answers** setting decides whether each event needs its own answers or one answer covers them all, like a waiver signed once for the whole season.

## Hold a task until a form is answered

Link a task to a form the same way: on the task, **Add link**, find the form, and pick **is blocked by**. The task shows as blocked until the form is answered:

- **For each item**: until somebody answers the form about this task. The release checklist gets filled in once per release.
- **Once per person**: until you've answered it, once, anywhere. The safety briefing counts on every task that needs it.

**Fill in** appears beside the form in the task's connections, and answering from there answers it about that task. A task can also wait on one response, which unblocks it once the response is submitted.

## Put a form on a task, file or notice page

A form can sit on the page of every task of a type, every file in a collection, or every notice, so each one gets its own answers: a sign-off on each design file, a checklist on each bug report.

1. Open the page's layout in the [layout editor](layouts.md).
2. Select **Add** and pick the form under **Forms**.
3. Optional: make it **Required**.

The page shows that item's responses, and **Fill in** for anyone who can open the form. A required form is asked in the dialog that adds a task or a notice, and an item without an answer shows it as missing, the way an empty required field does. Files put into a collection aren't asked as they go in: open the file and fill it in there.
