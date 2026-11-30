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
3. Pick the kind of **Answer**: text, a number, a date, a choice, a person, a file, a signature, and every other kind of field the app has.
4. For a choice, add its options.
5. Optional: write **Help text**, shown under the question.
6. Turn on **Required** if people have to answer it.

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

Asking people again puts the form back in front of everyone who answered before. Their earlier responses stay where they are, marked **No longer counts**.

Changed your mind about a draft? **Discard changes** puts the form back to its published version.

## Choose how the form takes answers

These sit at the top of the **Edit** tab, under **How it takes answers**.

| Setting | What it does |
|---|---|
| **One response per person** | Each person answers each version once. Off, people can answer as many times as they like. |
| **People can edit after submitting** | People can change their own answers after they submit them. Off, a submitted response stays as it is unless someone who can edit the form sends it back. |

## Fill in a form

1. Open the form. Its **Fill in** tab is the first one.
2. Answer the questions.
3. Select **Save draft** to finish later, or **Submit** when you're done.

**Submit** waits until every required question is answered, and says how many are left. Once you've submitted, your answers show on the **Fill in** tab. **Edit** appears there when the form lets people edit after submitting, and **Answer again** when it takes more than one response from each person.

Each person sees only their own responses. Whoever can edit the form sees all of them.

## Read the answers

Everything below takes edit access to the form.

- **Responses** is a table of every response, one column per question, with who answered, the version, and whether it's a **Draft**, **Submitted**, **No longer counts** or **Archived**. Pick another **Version** to see its answers under its own wording. Select a response to open it.
- **Summary** counts how each question was answered: a bar for each option of a choice, a tick box or a scale, and how many people answered the rest.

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
