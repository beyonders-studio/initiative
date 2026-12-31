---
icon: lucide/tags
---

# Tags

**Tags** are labels you stick on things so that future you can find them again. A tag can also hold a value, which makes it the way to add a field Initiative didn't think of: "Budget code", "Delivery day", "Signed off by".

A tag lives at one of two levels. The **community's** tags work on anything in every initiative, so `urgent` or `spring-gala` rounds up everything on that subject wherever it is. An **initiative's** own tags are offered only on what's in that initiative, which keeps Wholesale's "Delivery day" out of everybody else's way. Either kind goes on every [tool](tools.md) and on most of what's inside them: tasks, events, wiki pages, collections, form responses and a plug-in tool's rows. The one exception is a single counter, which can't be tagged, though its counter group can.

!!! tip "Six good tags beat sixty bad ones"
    A handful you actually use will serve you far better than a sprawling system invented during one enthusiastic afternoon in February and never touched again. Name them for how you'll want to search later, not for how you feel about the thing right now.

## Tag something

You need edit access to the thing you're tagging.

1. Find where it takes tags. On a tool, that's the **Add tags...** box under **Tags** in the strip at the top of its page. On a task, it's the **Tags** field, and on a wiki page, **Tags** above the page.
2. Start typing the tag's name.
3. Pick the tag from the list.

It's saved as soon as you pick it. To take a tag off, select the **×** on it.

The list puts the community's tags under **Community** and the initiative's own under its name. A select tag has a row for each of its choices, such as "Approval: Draft" and "Approval: Approved", so picking a choice is one click like any other tag. Picking "Approved" on something marked "Draft" swaps one for the other; a multi-select keeps every choice you pick.

## Make a new tag

Anyone in the community can make a tag, and anyone in an initiative can make one of its own.

1. Wherever you'd add a tag, type the new tag's name.
2. Select **Create "your-tag"**.
3. Under **Type**, keep **No value** for a plain label, or pick what it holds (see [What a tag can hold](#what-a-tag-can-hold)). A **Select** or **Multi-select** asks for its options, **Money** for its currency, and a **Counter** for its step and limits.
4. Under **Level**, choose **Community**, or the initiative of what you're tagging.
5. Pick a **Color**, or keep the one it suggests.
6. Select **Create**.

**Level** starts on **Community** for a plain tag and on the initiative for one that holds a value, since a field like "Delivery day" usually only means something where it was invented. The tag goes onto the thing you were tagging, and from then on it's offered everywhere its level reaches.

## Add your own fields with tags { #tags-that-hold-a-value }

A tag with a type is a field. Put one on something the usual way and it goes on empty, ready to fill in:

- A select or multi-select tag shows its choice on the chip itself ("Approval: Draft").
- Any other kind gets a row of its own under the tags, with the tag's name and a box for the value. On a tool's page, the rows sit under the strip. The **×** at the end of a row takes the tag off.

A [layout](layouts.md#put-a-field-on-a-layout) can also place a tag as a field of its own, on a card, in a table column or on a page. Something only one tool's items need, like the van on one project's deliveries, is better as that tool's own [property](tools.md#properties).

### What a tag can hold { #what-a-tag-can-hold }

| Type | Holds |
|---|---|
| **No value** | Nothing: a plain label, which is what most tags are. |
| **Text** | Anything typed. |
| **Number** | A number, for sorting and filtering by size. |
| **Checkbox** | Yes or no. |
| **Date** | A day. |
| **Date & time** | A day and a time. |
| **URL** | A link. |
| **Select** | One option from a list you set, each with a color. |
| **Multi-select** | Several options from that list. |
| **Person** | Somebody who can open the thing it's on. |
| **Money** | An amount, in the one currency it names. |
| **Scale** | 0 to 100. A layout draws it as a percentage, stars or a bar. |
| **Counter** | A number you tap up and down by its step, never past the limits you give it. **Reset** sends it back to where it started. A layout draws it as a number, a bar or a clock. |
| **File** | One file from the initiative's Files: pick one, or make one with **New file**. A document, whiteboard, spreadsheet or smart link shows in place on the item's page; any other file is a link to it. For several files, add them as links instead. |
| **Signature** | Who signed and when. **Sign** asks for your name under a statement of what signing means, and you only ever sign as yourself. A copy of the thing comes unsigned, and the thing's page says if it changed after it was signed. |

What a tag holds is chosen when it's made and stays that way; its options, its currency and a counter's step and limits can change later. Where a select tag is a field of its own on a page, typing a new option there adds it to the list, for anyone who can edit the thing. Two people tapping the same counter at once both count. Anyone who can edit something can sign its signature field or clear it, and clearing has no undo: putting a signature back takes its signer signing again.

## File tags under other tags

Put a slash in a tag's name and it files itself under the part before the slash: `books/fiction` and `books/poetry` sit under `books`. Lists and the sidebar show them as a tree you can open and close, and choosing `books` includes everything filed under it.

Renaming `books` doesn't move the tags under it, because they're filed by their own names. Rename those too if you want them to follow.

## Find things by tag

- **Filter a list.** On a tool's tab, select **Filters** and pick tags under **Tags**. In a project, use **Filter by tag** under **Filters**. You get everything carrying any of the tags you picked.
- **Browse a list by tag.** On a tool's tab, choose **Tags** under **View**. The tag tree sits beside the list (or along the top, on a phone), with a row for each choice of a select tag. Select a tag to see what carries it, and ++ctrl++-click more (++cmd++-click on a Mac) to add them. **Not tagged** shows what has none.
- **Open the tag's page.** Select **Tags** next to **Initiatives** at the top of the sidebar. The community's tags come first, then each initiative that has tags of its own, which opens and closes the way it does under **Initiatives**. Select a tag, or one choice of a select tag to see only what holds that choice.

A tag's page shows how many things carry it, with a tab for each kind of tool. A tab counts the tools and the tagged things inside them, so a tag on three projects and eight of their tasks reads "Projects (11)". Each tab has a table of the tools themselves, which you can search and sort, and below it the things inside them that carry the tag: a tagged task is under **Tasks** on the **Projects** tab, a tagged wiki page under **Pages** on **Wikis**.

![A tag's page, with a tab for each kind of tool](../images/tags/tag-page.webp#only-light)
![A tag's page, with a tab for each kind of tool](../images/tags/tag-page.dark.webp#only-dark)

## Who looks after the tags { #who-looks-after-tags }

Putting tags on things is everybody's job. Changing a tag itself (its name, color or options, its level, merging it or deleting it) changes it on everything at once, so that's for the people who look after its level:

| Tag | Who changes it |
|---|---|
| The community's | Community admins |
| An initiative's | That initiative's managers, and community admins |

They find every tag they look after in settings: **Community settings** › **Tags** lists every tag in the community under its level, with how many things carry each, and **Initiative settings** › **Tags** lists the initiative's own.

Everyone in the community sees the community's tags, and only people in an initiative see that initiative's. You can see a tag without being able to open everything it's on: its page lists only what you can open. For something private to one project or calendar, use a [property](tools.md#properties) instead. A [guest](../sharing/guests.md) who isn't in the initiative sees only the tags on what was shared with them, and ones nobody has used yet.

## Rename, recolor or change a tag's options

From the tag's page:

1. Select **Edit**.
2. Change the name or the color.
3. Select **Save**.

Or from the sidebar:

1. Select **Tags** in the sidebar.
2. Select **Edit tags** (the pencil).
3. Select the pencil beside the tag.
4. Change the name or the **Color**, then select **Save**.
5. Select **Done editing**.

A select tag's options, a money tag's currency and a counter's settings change in settings:

1. Open **Community settings** › **Tags**, or **Initiative settings** › **Tags** for an initiative's own.
2. Open the **⋯** beside the tag and select **Edit**.
3. Change what you need: the **Name**, the **Options** and their colors, the **Color**.
4. Select **Save**.

Renaming updates the tag everywhere at once, so there's no find-and-replace and no forgotten stragglers. It also means `urgent` only becomes `URGENT!!!` when somebody who looks after it decides it should.

## Move a tag to another initiative or to the community { #move-a-tag }

A tag Wholesale invented that turns out to be useful everywhere can move up to the community, and one the community made that only Wholesale ever used can move down into it. You need to look after both ends, so a community admin moves any tag, and a manager of two initiatives moves tags between those two.

1. Open **Community settings** › **Tags**, or **Initiative settings** › **Tags**.
2. Open the **⋯** beside the tag and select **Move…**.
3. Under **Move to**, pick where it goes.
4. Select **Move**.

Moving a tag into an initiative takes it off anything outside that initiative, and the dialog says how many things that is before you select **Move**. Moving one to the community takes it off nothing.

## Merge two tags into one { #merge-tags }

For the afternoon somebody notices `bday`, `birthday` and `Birthday!` all doing the same job.

1. Open **Community settings** › **Tags**, or **Initiative settings** › **Tags**.
2. Open the **⋯** beside the tag you want gone and select **Merge into…**.
3. Under **Into**, pick the tag to keep. Only tags holding the same kind of value are offered, and money only in the same currency.
4. Select **Merge**.

The tag you kept takes the other one's values, its options and the saved filters and layouts that named it, and the other goes to the trash. Where something carried both, the more recently changed value stays. Merging into another initiative's tag takes it off anything outside that initiative, and the dialog says how many first. You need to be able to edit everything the merged tag is on; if you can't, nothing changes and it says so.

## Tag lots of things at once

1. On a tool's tab, open **More actions** and select **Select items**. In a project's table, select **Select** instead.
2. Tick everything you want to tag.
3. Select **Edit tags** (**Edit Tags** in a project).
4. On the **Add** tab, pick the tags to add. On the **Remove** tab, pick the ones to take off.
5. Select **Apply**.

You need edit access to everything you picked.

## Delete a tag

Deleting a tag is for whoever [looks after it](#who-looks-after-tags). From the tag's page:

1. Select **Delete**.
2. Select **Delete** again to confirm.

To delete one or several from the sidebar:

1. Select **Tags** in the sidebar, then **Edit tags**.
2. Tick the tags, or **Select all tags**.
3. Select **Delete selected**.
4. Select **Delete** to confirm.

In **Community settings** › **Tags** or **Initiative settings** › **Tags**, it's **Delete** in the **⋯** beside the tag.

A deleted tag disappears from everything that had it and goes to the trash. Restore it from **Trash** in your own settings before the retention period ends and it comes back on everything it was on. See [Trash](../account/profile-and-preferences.md#trash).
