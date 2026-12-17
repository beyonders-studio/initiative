---
icon: lucide/pen-line
---

# Writing & formatting

Text documents, wiki pages and posts are all written in the same editor, so once you've written one you can write all three. A post gets a shorter toolbar, since a notice is a place to say something rather than typeset it, but the `/` menu has everything in all three.

Writing something in the editor needs edit access to it. Everyone else reads the page, and the toolbar doesn't appear.

A text document or wiki page saves itself, and other people's changes appear as they type ([Files](files.md#work-on-a-file-with-other-people-at-the-same-time) has the details). A post saves when you post it, or when you select **Save** after editing it.

## Format text

A text document or wiki page has menus along the top, each command where Word keeps it, and a toolbar under them for what you reach for every few words. Select the words, then pick from the toolbar:

- **Undo** and **Redo**.
- **Text style**: **Normal text**, **Title**, **Subtitle**, **Heading 1** to **Heading 6**, **Quote** or **Code block**.
- **Font** and **Font size**. Pick a size from the list, or type any other at the bottom of it and press ++enter++.
- **Bold**, **Italic**, **Underline** and **Strikethrough**.
- **Text Color** and **Highlight color**, each with a bar under it in the color the selected words already have.
- **Insert link**.
- **Align** and **Line & paragraph spacing**, then **Bulleted list**, **Numbered list** and **Checklist**. Selecting a list's button again turns the list back into paragraphs.

![The font menu open over a document, with each font's name drawn in that font](../../images/releases/font-menu.webp#only-light)
![The font menu open over a document, with each font's name drawn in that font](../../images/releases/font-menu.dark.webp#only-dark)

The rest is in the menus, with each one's keyboard shortcut beside it:

- **File**: **Export as** and **Version history** in a text document, and **Import…**.
- **Edit**: **Undo**, **Redo** and **Clear document…**.
- **View**: **Show contents** and **Fullscreen** in a text document, and **Markdown source**. The arrows at the far end of the menus open full screen too.
- **Insert**: **Link**, then pictures, tables, embeds, widgets and the rest of what's [below](#insert-anything-with).
- **Format**: **Text** (**Bold** through **Subscript** and **Superscript**), **Paragraph styles**, **Bullets & numbering**, **Clear Formatting**, and **Theme** in a text document.
- **Layout**: **Columns**, **Align & indent** and **Line & paragraph spacing**, and **Text wrapping** while a picture or shape is selected.
- **Tools**: **Dictate**, and a text document's **Summary**.

**Line & paragraph spacing** works as it does in Word: pick **Single**, **1.15**, **1.5** or **Double** for the selected paragraphs, add or remove the space before and after them, or set any of the three in **Custom spacing…**. ++enter++ carries a paragraph's spacing on to the next one, text pasted from Word or Google Docs keeps its own, and PDF and Word exports keep it too.

Once one menu is open, pointing at another opens it, and the left and right arrow keys move between them. Somebody who can only read a text document still gets **File** and **View**, to export it or read it full screen.

When the editor is narrow, whatever doesn't fit moves behind **More formatting** (**…**) at the end of the toolbar, which opens the same buttons as a second row. Selecting words also brings up a small toolbar right beside them.

A post has no menus. Its toolbar keeps undo, the text style, **Bold**, **Italic**, **Underline**, **Strikethrough**, **Insert link**, the lists and **Insert** (the **+** at the end), with **Align** and **Clear Formatting** behind **More formatting**.

From the keyboard, ++alt+f10++ (++option+f10++ on a Mac) moves from the text to the toolbar. The arrow keys move between its buttons, ++tab++ leaves it, and ++esc++ takes you back to where you were typing.

Markdown shortcuts work as you type: `#` and a space starts a heading, `-` and a space a bulleted list, `1.` and a space a numbered list, `>` and a space a quote, and `**` around a word makes it bold. A colon and a word (`:tada`) offers emoji.

## Insert anything with /

Type `/` at the start of a line, or anywhere, and keep typing to narrow the list. Pick an entry with the mouse or ++enter++.

The list holds paragraphs, headings, tables, lists, quotes, callouts, code, a divider, YouTube videos and tweets, pictures, drawings, diagrams, statuses, smart chips, embeds, widgets, columns and alignment. Type `3x4` and it offers a table that size.

![The list that opens after typing a slash on a new line of a wiki page](../images/editor/slash-menu.webp#only-light)
![The list that opens after typing a slash on a new line of a wiki page](../images/editor/slash-menu.dark.webp#only-dark)

The **Insert** menu (in a post, **Insert** at the end of the toolbar) has the same things for people who'd rather click: **Horizontal rule**, **Image**, **Table**, **Status**, **Drawing**, **Callout**, the video and tweet embeds, **Smart chip**, **Embed** and **Widget**. An entry with an arrow opens its choices beside it. Columns are in the **Layout** menu.

## Add a callout

A callout is a colored panel for the thing nobody should miss. Unlike a quote, it can hold anything: lists, a table, code.

1. Type `/callout`.
2. Pick the kind: **Info**, **Note**, **Tip**, **Success**, **Warning** or **Error**.
3. Type inside it.

Click the callout's icon to change its kind, or choose **Remove callout** to take the panel away and keep the words. The arrow in its corner folds it down to its first line (**Collapse callout**), so put a title on that line and a long aside becomes one line until somebody wants it. Folding is saved with the page for everyone.

## Add a status

A status is a word in a colored pill, set by hand: *Done*, *Blocked*, *Waiting on the HOA*.

1. Type `/status` and pick **Status**.
2. Click the new pill.
3. Type the **Status text** and pick a color (**Grey**, **Blue**, **Green**, **Yellow**, **Red** or **Purple**).

**Change status** on the pill changes it later, and **Remove status** takes it out. For a status that keeps itself up to date, use a [smart chip](#smart-chips).

## Add a table

1. Type `/table` and pick **Table**, or choose **Insert** › **Table**.
2. Fill in **Number of rows** and **Number of columns**.
3. Confirm.

Click in a cell and open **Table actions** (the small arrow in the cell) to **Insert row above**, **Insert row below**, **Insert column left**, **Insert column right**, **Delete row**, **Delete column**, **Delete table**, **Header row** or **Header column**.

To merge cells, drag across them, open **Table actions** and choose **Merge cells**. **Unmerge cells** splits them back. It's how you get the heading over three columns and the row label that runs down two.

A table fills the width of the page, in a PDF too. Drag the edge between two columns to set how wide they are.

For the look of a cell, or of several you've dragged across, select **Format cells** beside **Table actions**. It has the words' style, size and colors, where they sit in the cell, its fill and its borders. **No border** takes the lines away on the page and in PDF and Word copies, for when you only want names and phone numbers to line up.

## Add a picture

1. Choose **Insert** › **Image**, or type `/image`.
2. Pick where it comes from: **URL** for a web address, **File** to upload from your device, or **Files** for a picture already in your initiative's Files.
3. Type **Alt text**, a short description for someone who can't see it.
4. Confirm.

You can also paste a picture, or drag one onto the page. Then:

- Drag the handles on a selected picture to resize it.
- **Add Caption** puts a caption under it.
- Click a picture while reading to see it full size, and zoom with a pinch, a double-tap, ++ctrl++ and the scroll wheel, or the buttons along the top.

A picture from **Files** goes in as the file is right now. Upload a newer version of the logo tomorrow and this page keeps today's, which is usually what you want for the minutes. Pictures in a document belong to its initiative, and anyone who can read the document sees them, whoever the original file is shared with.

## Wrap text around a picture or shape

A picture or shape starts in line, sitting in the text like one very large letter. Move it to the edge and the paragraph flows around it, or put it behind or in front of the words. That's the diagram beside the paragraph about it, or the arrow pointing at the one sentence everybody skips. This works in documents, wiki pages and posts.

1. Select the picture or shape.
2. Select **Text wrapping** on the bar that appears with it.
3. Pick a layout.

The same choice is under **Layout** › **Text wrapping** in the menu bar, and in the menu you get by right-clicking it.

| Layout | What the text does |
|---|---|
| **In line with text** | Stops beside it and goes on below it, as it does for a new one |
| **Wrap text, on the left** | Flows down its right side, with the picture at the left edge |
| **Wrap text, on the right** | Flows down its left side, with the picture at the right edge |
| **Behind text** | Runs over it, as if it weren't there |
| **In front of text** | Runs under it, so it can hide a few words |

To move one, select it and drag it. In line, it goes where you let go in the text. At an edge, it goes to the start of the paragraph or heading you drop it on, and to the edge on the side you dropped it. Behind or in front, it stays exactly where you drop it, and ++ctrl++ (++cmd++ on a Mac) with an arrow key nudges it a pixel at a time (++shift++ makes that ten). **Format** gives its exact place too, as **From the left** and **From the line**.

Text wraps only around a picture or shape in a plain paragraph or heading. One in a list, a table, a quote, a callout or a column stays in line, and **Text wrapping** is greyed out there with the reason. On a narrow screen, like a phone, everything sits in line so the words have room, and goes back to its layout on a wider one.

PDF and Word exports keep the layout. Markdown has no way to say it, so there the picture sits where it was in the text.

## Add a drawing

A drawing is a small whiteboard inside the page.

1. Type `/drawing` and pick **Drawing**.
2. Draw.
3. Select **Save drawing**.

It sits on the page as a picture. Select it and choose **Edit drawing** to open it again.

## Draw a diagram from text

Flowcharts, sequence diagrams and the like can be written as text in [Mermaid](https://mermaid.js.org/), and the editor draws them as you type.

1. Type `/diagram` and pick **Diagram**.
2. Write the diagram's text in the block.

Readers see the picture without the text in their way. Any code block set to Mermaid in **Select language** is drawn the same way, and a mistake shows as "This diagram has a mistake in it" with what's wrong.

## Lay text out in columns

Choose **Layout** › **Columns** and pick a layout, from **2 columns (equal width)** to **4 columns (equal width)**, or type `/columns`. Type into each column like a small page of its own.

To change the layout later, click in a column and pick another one. Go down to fewer columns and the words from the ones that went move into the last one left.

## Embed a YouTube video or a tweet

1. Type `/` and pick **Embed YouTube Video** or **Embed Tweet**.
2. Paste the link.

Pasting a YouTube or X link on its own line offers to embed it too.

## Show a task's status, a date or a number with a smart chip { #smart-chips }

A link tells you something exists. A smart chip tells you what it's doing right now, and keeps telling you without anyone maintaining it. Move a task to Done and every chip pointing at it turns green, in every file that mentions it, with nobody editing a word, so last month's meeting notes are accurate today without anybody touching them.

1. Type `/` and the fact you want, like `/task status`, and pick it.
2. Pick the thing from the list. It opens on what you've worked on most recently, so there's often nothing to type.

Or choose **Insert** › **Smart chip**, pick the fact, then pick the thing.

| Smart chip | Shows |
|---|---|
| **Task status** | The column it's in, in that column's color |
| **Task assignee** | Who's holding it |
| **Task due date** | When it's due, in red once that's passed unless it's done |
| **Task priority** | How urgent somebody said it was |
| **Task checkbox** | A box and the task's name. Tick it and the task is done |
| **Project progress** | Tasks done out of all of them, like **2 / 5** |
| **Event date** | When it happens, dimmed once it has |
| **Contact phone** | Their first phone number. Click to call |
| **Contact email** | Their first email address. Click to write |

Hover a chip to see what the thing is called and what kind of thing it is, and click it to go there.

The task checkbox is the one chip you can use. Only people who can edit the task get a working box; everyone else just sees it ticked or not. An ordinary checklist ticks a line on this page and nothing else, which is right for an attendance list. When the line is real work, use a task checkbox, and ticking it in the minutes ticks it on the board too.

Chips work in text documents, wiki pages and posts. They point only at things in the page's own initiative.

!!! note "What other people see"
    A chip shows what the reader can see. Somebody who can't open the task sees the name it had when the chip went in, and nothing about its state. An exported PDF or Word file shows that name too, since a printed page can't keep itself up to date.

## Show something in full with an embed { #embeds }

A chip shows one fact. An embed shows the whole thing in a panel of its own: its name and the description somebody wrote for it (a task's notes, what a calendar is for). Embed a text document or a wiki page and you get the page itself, read-only, in a scrolling pane. A spreadsheet, a whiteboard or an upload shows its name.

1. Type `![[` and start typing the thing's name.
2. Pick it.

Or choose **Insert** › **Embed**, find the thing under **One thing**, and select **Embed**.

Already have a `#` link to it? Hover the link and choose **Show in full**. **Show as a link**, in the embed's corner, turns it back.

To show tasks matching a filter instead of one thing:

1. Choose **Insert** › **Embed**.
2. Select **Tasks matching a filter**.
3. Type a **Label**, like "Open launch tasks".
4. Under **From**, pick one project or **Every project in this initiative**.
5. Set the filter.
6. Pick how to show them: **List**, **Table** or **Count**.
7. Select **Embed**.

A page that says "Open launch tasks: 7" means it, today and next week. For one thing, **Embed settings** changes **Show as** between **Card** (everything) and **Chosen details** (just the fields you pick).

Embeds read live, like chips: rewrite the task's description and every page embedding it says the new thing. The arrow in an embed's corner folds it to its name, and that's saved with the page; a reader can still open it for themselves. An embedded page's own embeds show as names only, so two pages that embed each other don't go on forever.

## Put a chart or a number in a page { #widgets }

Any widget a [dashboard](dashboards.md) has can sit in a text document, wiki page or post, so the paragraph explaining why there are 40 open tasks can have the chart of them right underneath. It's the same widget with the same settings.

You need to be able to edit the page.

1. Type `/widget`, or choose **Insert** › **Widget**.
2. Pick a widget and select **Add Chart** (or whichever widget you picked).
3. [Point it at your data](dashboards.md#point-a-widget-at-your-data) and select **Save**.

It reads the page's own initiative, and each reader sees only the numbers they could already open, so somebody who can't open the project counts none of its tasks. While you're editing you see your changes straight away; everyone else gets them when the page next saves, within about half a minute. The widget's menu has **Configure** and **Remove**.

To make a widget taller or shorter, drag the bar along its bottom edge, or select the bar and press the up and down arrow keys. Double-click the bar to fit it to what it holds again.

A text document exported on its own page, from **File** › **Export as** or **Send to…**, shows each widget in its Word, PDF or Markdown copy as a picture of it as you see it. Exported from anywhere else, a copy shows the widget's title.

## Suggest changes instead of making them

Suggesting is for the edit you'd rather propose than make: the line edit on a friend's chapter, or the HOA newsletter where three people have strong feelings about one comma. You edit the way you always do, and every change waits, marked as yours, until somebody who can edit accepts or rejects it.

Anyone who can edit a text document or wiki page can suggest in it. In a document, **Live collaboration** has to be ticked, because suggestions live in the copy everyone has open.

1. Open the document, or open the page and select **Edit this page**.
2. Select **Editing** at the start of the toolbar, then **Suggesting**.
3. Edit.

What you type shows in your color, underlined, and what you delete stays put, struck through. Bold, italic, underline and strikethrough show with a dotted underline, and a paragraph you split or join gets a ¶ where it happens. Each suggestion gets a card in the margin with your name on it. Delete words you suggested yourself and they just go. Headings, lists, tables, links, pictures and the rest of the toolbar and menus wait until you switch back to **Editing**.

![A document being suggested in: a sentence added and a word taken away, with a card for each in the margin](../../images/releases/suggestions.webp#only-light)
![A document being suggested in: a sentence added and a word taken away, with a card for each in the margin](../../images/releases/suggestions.dark.webp#only-dark)

Pick **Viewing** under the same switch to read the document with typing off. It starts with the suggestions hidden, so you read it as it stands, and **Show suggestions** in the toolbar brings them back. People who can only read the document are always in Viewing, and get **Show suggestions** above it whenever it holds any. They see the cards, but not **Accept**, **Reject** or the conversations.

### Accept or reject a suggestion

1. Select the suggestion in the text, or its card in the margin.
2. On its card, select **Accept** (the tick) or **Reject** (the cross).

To settle all of them at once, open the switch at the start of the toolbar and pick **Accept all** or **Reject all**. Accepting or rejecting is an edit like any other, so [version history](tools.md#version-history) puts it under your name, and the words a suggestion added under the name of whoever suggested them. On a narrow screen, tap a suggestion in the text to open its card.

### Talk about a suggestion

Select a suggestion and write in the box on its card. Only people who can edit the document see these conversations, and they stay out of the comments under it. A conversation stays with the document once its suggestion is settled, and comes back with it if you restore a version that still had it.

??? techspec "How suggestions are kept"
    A suggestion is state on the text it marks (`suggestion`: its id, `insert`, `delete` or `format`, who made it and when, and the format the words had), or on the block after a paragraph break it adds (`split`) or takes away (`join`). It travels with the document's live copy and is kept in its history. The document's saved content, which search, exports, AI summaries, plug-ins and the API read, is the document with every suggestion left out. A write of that content through the API keeps the suggestions in the paragraphs it leaves alone, and the paragraphs it changes take the words as written; `replaces_suggestions` makes it replace them all, as restoring a version does. A conversation is made of comments said to the document's editors (`audience` `editors`, with the suggestion's `suggestion_id`); the database lets only people who can edit the document read or write them, and `GET /comments/?audience=editors` lists them.

## Jump around a long document

**View** › **Show contents**, in a text document, lists its headings, nested the way you wrote them. Pick one and the page scrolls there, and the list marks where you are as you read. It stays open or closed the way you last left it. On a phone it opens over the document.

A wiki page lists its headings in the page tree instead. See [Wikis](wikis.md).

## See a page as Markdown

**View** › **Markdown source** turns the whole page into its Markdown text. Choose it again to turn the text back into a page. To bring in Markdown from somewhere else, turn the page into Markdown, paste it in, and choose it again.

Whatever you leave alone in the Markdown comes back exactly as it was, with its colors, cell borders, picture sizes and widgets. A paragraph, table or picture you change there is read from its Markdown, so it keeps what Markdown can say (bold, links, headings) and loses the rest.

It's greyed out while the page holds suggestions, because Markdown has no way to write one down. Accept or reject them first.

??? techspec "How the editor writes things in Markdown"
    Everything round-trips: callouts are written as Obsidian and GitHub write them (`> [!warning]`, `> [!warning]-` when folded), merged table cells as MultiMarkdown does (`||` and `^^`), columns as Pandoc fenced divs (`:::: {.columns}`), a drawing as its scene in an `excalidraw` code block, a `#` link as `[[task:12|Roll call]]`, a smart chip as `[[task:12:status|Roll call]]`, an embed as `![[task:12|Roll call]]` and a mention as `@[](4)`. An export to Markdown keeps each drawing's scene; Word and PDF exports leave drawings out.

## Dictate, import or start over

- **Tools** › **Dictate** (where your browser can do it) types what you say, until you select **Stop dictating** at the end of the menus.
- **File** › **Import…** loads a document you exported as **Importable file (.json)** back into the page.
- **Edit** › **Clear document…** empties the page, after asking. **Undo** brings it back.

To read without typing by accident, switch to **Viewing** (see [Suggest changes](#suggest-changes-instead-of-making-them)).

The count under the text shows how many characters and words there are. Under a post, it shows how many of its 10,000 characters are left.

## Get help writing from AI

Where your community has AI switched on, select some text for **Writing help** (**Rewrite**, **Shorten**, **Fix spelling and grammar**, **Translate…**), or type `/` and pick **Continue writing**. A text document also has **Tools** › **Summary**. Nothing goes in until you choose **Insert** or **Replace**. See [AI features](../account/ai-features.md).

## Mention people and link to things

Type `@` for a person, `#` for anything in the initiative, and `[[` to link to a tool or make one on the spot. See [Mentions & links](mentions-and-links.md).
