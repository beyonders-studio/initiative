---
icon: lucide/pen-line
---

# Writing & formatting

Text documents, wiki pages and posts are all written in the same editor, so once you've written one you can write all three. A post gets a shorter toolbar, since a notice is a place to say something rather than typeset it, but the `/` menu has everything in all three.

Writing something in the editor needs edit access to it. Everyone else reads the page, and the toolbar doesn't appear.

A text document or wiki page saves itself, and other people's changes appear as they type ([Files](files.md#work-on-a-file-with-other-people-at-the-same-time) has the details). A post saves when you post it, or when you select **Save** after editing it.

## Format text

A text document or wiki page has tabs along the top, with each command where Word keeps it. Select the words, then pick from **Home**:

- **Font** and **Font size**, with **Larger text** and **Smaller text** beside them. The [theme](#give-a-document-a-theme)'s Heading and Body fonts come first in the font menu, and text set in one changes when the theme does. Every font is below the line by its own name, and stays put. Type to search them. For the size, pick a size from the list, or type any other at the bottom of it and press ++enter++.
- **Bold**, **Italic**, **Underline**, **Strikethrough**, **Subscript** and **Superscript**.
- **Highlight color** and **Text Color**, each with a bar under it in the color the selected words already have.
- **Clear Formatting**.
- **Bulleted list**, **Numbered list** and **Checklist**. Selecting a list's button again turns the list back into paragraphs, and the arrow beside **Numbered list** picks how it counts and, with **Start at…**, the number it starts from. The arrow beside **Bulleted list** has [bullets to pick from](#bullets).
- Alignment, and **Line & paragraph spacing**.
- The styles, each drawn as it will look: **Normal text**, **Title**, **Subtitle**, **Heading 1** to **Heading 6**, **Quote** and **Code block**.

![The font menu open over a document, with each font's name drawn in that font](../../images/releases/font-list.webp#only-light)
![The font menu open over a document, with each font's name drawn in that font](../../images/releases/font-list.dark.webp#only-dark)

The rest of the top row:

| Open | For |
|---|---|
| **File** | **Export as**, **Version history**, **Import…** and **Clear document…** |
| **View** | [How the page looks to you](#change-how-a-page-looks-to-you) |
| **Insert** | Tables, pictures, links and the rest of what's [below](#insert-anything-with) |
| **Design** | [A document's theme](#give-a-document-a-theme) |
| **Layout** | [Paper, margins, columns and breaks](#set-up-the-page-for-printing), indents, and spacing |
| **Tools** | **Dictate**, **Find and replace**, and AI where your community has it on |
| **Table design** and **Table layout** | [The table](#add-a-table) your cursor is in. They leave when you do. |

**Undo**, **Redo** and the **Find** box stay in the top row whichever tab you're on. A wiki page leaves out **Light or dark** and **Fullscreen**.

**Line & paragraph spacing** works as it does in Word: pick **Single**, **1.15**, **1.5** or **Double** for the selected paragraphs, add or remove the space before and after them, or set any of the three in **Custom spacing…**. ++enter++ carries a paragraph's spacing on to the next one, text pasted from Word or Google Docs keeps its own, and PDF and Word exports keep it too.

When the window is narrow, whatever doesn't fit waits behind **More commands** (**…**). On a phone each tab is one row that you swipe along. Selecting words also brings up a small toolbar right beside them.

A post has no tabs. Its toolbar keeps undo, the text style, **Bold**, **Italic**, **Underline**, **Strikethrough**, **Insert link**, the lists and **Insert** (the **+** at the end), with **Align** and **Clear Formatting** behind **More formatting**.

From the keyboard, ++alt+f10++ (++option+f10++ on a Mac) moves from the text to the commands above it. The arrow keys move between them, ++tab++ leaves it, and ++esc++ takes you back to where you were typing.

Markdown shortcuts work as you type: `#` and a space starts a heading, `-` and a space a bulleted list, `1.` and a space a numbered list, `>` and a space a quote, and `**` around a word makes it bold. A colon and a word (`:tada`) offers emoji.

## Insert anything with /

Type `/` at the start of a line, or anywhere, and keep typing to narrow the list. Pick an entry with the mouse or ++enter++.

The list holds paragraphs, headings, tables, lists, quotes, callouts, code, a divider, YouTube videos and tweets, pictures, drawings, diagrams, statuses, symbols, smart chips, embeds, widgets, columns and alignment. Type `3x4` and it offers a table that size.

![The list that opens after typing a slash on a new line of a wiki page](../images/editor/slash-menu.webp#only-light)
![The list that opens after typing a slash on a new line of a wiki page](../images/editor/slash-menu.dark.webp#only-dark)

The **Insert** tab has the same things for people who'd rather click. Columns are on the **Layout** tab. In a post, **Insert** at the end of the toolbar holds pictures, tables, videos, smart links, smart chips, embeds and widgets.

## Change a list's bullets { #bullets }

Open the arrow beside **Bulleted list** on the **Home** tab and pick a bullet. For one of your own:

- **Symbol…** opens the same panel as **Insert** › **Symbol**, to search by name.
- **Picture** takes one from your computer, from the initiative's files or from a web address, and draws it as tall as the text.

A bullet belongs to the level your cursor is in, so a list inside a list can have its own. PDF and Word copies keep your bullets. Both show the usual one in place of a picture from a web address, and Markdown has only one kind.

## Add a symbol

For the characters your keyboard doesn't have: a bullet, a Greek letter, ©, ½, → or the é in *café*.

1. Choose **Insert** › **Symbol**, or type `/symbol`.
2. Type what it's called, like `degree` or `omega`, or select a group from the row under the search, like **Math** or **Greek**, to jump to it.
3. Click the symbol.

It goes in as ordinary text where your cursor is, so it takes the font, size and color around it. Point at a symbol to see its Unicode name and character code. If you already know the code, search for that (`00A9` finds ©). The last few you picked wait under **Recent**.

![The Symbol panel open over a document at its math signs, showing the name and code of the not equal sign](../../images/releases/symbols.webp#only-light)
![The Symbol panel open over a document at its math signs, showing the name and code of the not equal sign](../../images/releases/symbols.dark.webp#only-dark)

## Add a callout

A callout is a colored panel for the thing nobody should miss. Unlike a quote, it can hold anything: lists, a table, code.

1. Type `/callout`.
2. Pick the kind: **Info**, **Note**, **Tip**, **Success**, **Warning** or **Error**.
3. Type inside it.

Click the callout's icon to change its kind, or choose **Remove callout** to take the panel away and keep the words. The arrow in its corner folds it down to its first line (**Collapse callout**), so put a title on that line and a long aside becomes one line until somebody wants it. Folding is saved with the page for everyone.

## Add a status

A status is a word in a colored pill, set by hand: *Done*, *Blocked*, *Waiting on the HOA*.

1. Choose **Insert** › **Blocks** › **Status**.
2. Type the word in the pill.
3. Pick a color under it (**Grey**, **Blue**, **Green**, **Yellow**, **Red** or **Purple**).
4. Press **Enter**, or select **Insert**.

Or type `/status` and pick **Status**, which puts the pill in first and asks for its word and color there.

**Change status** on the pill changes it later, and **Remove status** takes it out. For a status that keeps itself up to date, use a [smart chip](#smart-chips).

## Add a table

1. Choose **Insert** › **Table**.
2. Point at the size you want on the grid and click, or pick **Custom size…** and type one.

Click in a cell and two more tabs appear:

- **Table layout** adds and deletes rows and columns, merges cells, sorts, sets how words sit in a cell, and sizes the table. **AutoFit** fits it to what it holds or to the page.
- **Table design** has the table's style and the parts of it to show, ready-made cell styles, **Shading**, and the borders with their line style and pen color.

### Give a table a style

1. Click in the table and choose **Table design**.
2. Open **Table styles**, and point at one to try it on your table before you commit.
3. Select the one you want.
4. Under **Options**, turn on the parts you need: **Header row**, **Total row**, **Striped rows**, **First column**, **Last column** or **Striped columns**.

The stripes follow the rows, so add, delete or sort them and every other row is striped. **Total row** makes the last row stand out and keeps it last when you sort. The colors come from the document's [theme](#give-a-document-a-theme).

Anything you set on a cell yourself goes over the style, so the one cell you shaded red stays red. **None**, at the bottom of **Table styles**, takes the style off and leaves your own formatting.

Spreadsheets have [the same styles](files.md#turn-cells-into-a-table).

### Merge cells and hide the lines

To merge cells, drag across them and choose **Table layout** › **Merge cells**. It's how you get the heading over three columns and the row label that runs down two. Drag the edge between two columns to set how wide they are.

**No border**, under **Borders**, takes the lines away in PDF and Word copies too, for when you only want names and phone numbers to line up. Dotted gridlines show you where the cells are while you work, and **View** › **Table gridlines** hides them.

In a post, the same commands are in **Table actions** (the small arrow in the cell) and **Format cells** beside it.

## Add a picture

1. Choose **Insert** › **Picture**.
2. Pick where it comes from: **My computer**, **This initiative** for a picture already in Files, or **Web address**.
3. Select the picture and choose **Format** to type its **Alt text**, a short description for someone who can't see it.

You can also paste a picture, or drag one onto the page. Then:

- Drag the handles on a selected picture to resize it.
- **Add Caption** puts a caption under it, on the page and in PDF, Word and Markdown copies.
- Click a picture while reading to see it full size, and zoom with a pinch, a double-tap, ++ctrl++ and the scroll wheel, or the buttons along the top.

A picture from **This initiative** goes in as the file is right now. Upload a newer version of the logo tomorrow and this page keeps today's, which is usually what you want for the minutes. Pictures in a document belong to its initiative, and anyone who can read the document sees them, whoever the original file is shared with.

## Wrap text around a picture or shape

A picture or shape starts in line, sitting in the text like one very large letter. Move it to the edge and the paragraph flows around it, or put it behind or in front of the words. That's the diagram beside the paragraph about it, or the arrow pointing at the one sentence everybody skips. This works in documents, wiki pages and posts.

1. Select the picture or shape.
2. Select **Text wrapping** on the bar that appears with it.
3. Pick a layout.

The same choice is under **Wrap text** on the **Picture** or **Shape** tab, which shows up while one is selected, under **Layout** › **Wrap text**, and in the menu you get by right-clicking it.

| Layout | What the text does |
|---|---|
| **In line with text** | Stops beside it and goes on below it, as it does for a new one |
| **Wrap text, on the left** | Flows down its right side, with the picture at the left edge |
| **Wrap text, on the right** | Flows down its left side, with the picture at the right edge |
| **Top and bottom** | Stops above it and goes on below, with nothing beside it |
| **Behind text** | Runs over it, as if it weren't there |
| **In front of text** | Runs under it, so it can hide a few words |

To move one, select it and drag it. In line, it goes where you let go in the text. At an edge, it goes to the start of the paragraph or heading you drop it on, and to the edge on the side you dropped it. With **Top and bottom**, it goes above the paragraph you drop it on, as far across as you let go, or just slides sideways if you keep it between its lines. Behind or in front, it stays exactly where you drop it, and ++ctrl++ (++cmd++ on a Mac) with an arrow key nudges it a pixel at a time (++shift++ makes that ten). **Format** gives its exact place too, as **X** (from the left of the text) and **Y** (from its line). With **Top and bottom**, there's only **X**.

### Give it some breathing room { #distance }

1. Select a picture or shape with text beside, above or below it.
2. Choose **Format** on the **Picture** or **Shape** tab.
3. Under **Distance from text**, set how much space to leave on each side the text is on.

### Line things up on a grid

1. Choose **View** › **Layout** › **Page layout**.
2. Choose **View** › **Page grid** and pick how far apart the lines are.
3. Drag a picture or shape that is behind or in front of the text. Its top left corner jumps to the nearest lines, which carry on unseen into the margins.

Resizing works the same way for any picture or shape that isn't in line with the text: the edge that moves stops at a line. A rotated one snaps by its outermost points. Hold ++alt++ while you drag to put something between the lines, or untick **Snap to grid** in the same menu. The grid is for your eyes only and never prints.

### Line things up with each other { #line-up }

A picture or shape that is behind or in front of the text also lines up with what's around it as you drag it. A line shows what it met:

- **The page**: its middle, its margins, and its top and bottom edges, in **Page layout**.
- **Other pictures and shapes**: their edges and middles.
- **Even gaps**: beside two others, it stops where the gaps match.

Resizing stops at the same edges and middles. Hold ++alt++ to place something freely, or untick **View** › **Snap to objects**.

### Align and space things evenly { #align }

**Align** tidies up several pictures or shapes that are behind or in front of the text, all in one go:

1. Click the first one, then hold ++shift++ and click the others.
2. On the **Shape** or **Picture** tab, choose **Align**.
3. Choose an edge or a middle, such as **Line up top edges**. With three or more, **Distribute across** and **Distribute down** make the gaps between them equal, and the two at the ends stay put.

They line up with each other until you choose **Place on the page** in the same menu, and then each goes to the margins or the middle of its page. One on its own always goes to the page. Top, middle and bottom of the page need **View** › **Layout** › **Page layout**.

A group moves as one, and anything locked stays where it is. **Format** has the same buttons under **Align**.

### Keep your own guides { #guides }

A guide is a line you put on a page for pictures and shapes to snap to. Everybody who opens the document sees it, and it never prints.

1. Choose **View** › **Layout** › **Page layout**, then **View** › **Ruler**.
2. Drag from the ruler above the page for a line across it, or from the ruler beside the page for a line down it.
3. Drag a guide to move it, or drag it off the page to remove it.

A guide stays on its page when the text moves to another one. **View** › **Guides** hides them for you alone, or clears the page you're on for everybody.

### What else to know about wrapping

Text wraps only around a picture or shape in a plain paragraph or heading. One in a list, a table, a quote, a callout or a column stays in line, and **Text wrapping** is greyed out there with the reason. On a narrow screen, like a phone, everything sits in line so the words have room, and goes back to its layout on a wider one.

PDF and Word exports keep the layout and the distances, and a Word file you bring in keeps its own. Markdown has no way to say it, so there the picture sits where it was in the text.

## Stack and group pictures and shapes { #layers }

Pictures and shapes behind or in front of the text lie on top of each other like stickers on a laptop. **Layers** lists the pile, top one first, with **Text** where the words are. It works in documents, wiki pages and posts.

1. Select a picture or shape.
2. Choose **Layers** on the bar that appears with it. The list opens beside the page.
3. Drag one up or down by its handle to put it over or under the others. Drag it past **Text** to put it behind the words.

![A shape's tab open on Layers, listing a group named Crest over the text and a banner behind it](../images/editor/layers.webp#only-light)
![A shape's tab open on Layers, listing a group named Crest over the text and a banner behind it](../images/editor/layers.dark.webp#only-dark)

In the list you can also:

- Click a layer to select it on the page, which is how you get at the one buried under four others.
- Double-click its name to type a better one than "Rectangle: Rounded Corners".
- Hide it with the eye. Nobody sees it on the page or in exports until you show it again.
- Lock it with the padlock, so it can't be moved, changed or deleted by accident.

**Bring forward** and **Send backward** do the same without the list, on the bar or by right-clicking. The menu you get by right-clicking also goes all the way: **Bring to front** and **Send to back**.

### Keep several together as a group

1. Hold ++shift++ and click each picture or shape. They have to be behind or in front of the text, and on the same page.
2. Choose **Group** on the bar, or press ++ctrl+g++ (++cmd+g++ on a Mac).

The group now moves, resizes and stacks as one. Double-click a part to select it on its own, and drag a layer into or out of the group in **Layers**. **Ungroup**, or ++ctrl+shift+g++, takes it apart and leaves everything where it is.

PDF and Word exports keep the order, and Word gets a real Word group. Groups in Word, OpenDocument and Pages files you convert stay groups.

### Change how one looks

**Format**, the tab beside **Layers**, has the fill, outline, size, place, rotation, shadow and alt text of what's selected. With several selected, the fill, outline and shadow change on all of them, and the buttons under **Align** [line them up or space them evenly](#align).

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
    A chip shows what the reader can see. Somebody who can't open the task sees the name it had when the chip went in, and nothing about its state. A PDF, Word or Markdown copy shows what you see on the day you export it.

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

Embeds read live, like chips: rewrite the task's description and every page embedding it says the new thing. The arrow in an embed's corner folds it to its name, and that's saved with the page; a reader can still open it for themselves. A PDF, Word or Markdown copy of the page lists the tasks in each open task embed and the **Chosen details** of any other, as you see them when you export it. A **Card**, or a folded embed, prints only its name. A page embedded inside an embedded page shows as its name only, so two pages that embed each other don't go on forever.

## Put a chart or a number in a page { #widgets }

Any widget a [dashboard](dashboards.md) has can sit in a text document, wiki page or post, so the paragraph explaining why there are 40 open tasks can have the chart of them right underneath. It's the same widget with the same settings.

You need to be able to edit the page.

1. Type `/widget`, or choose **Insert** › **Widget**.
2. Pick a widget and select **Add Chart** (or whichever widget you picked).
3. [Point it at your data](dashboards.md#point-a-widget-at-your-data) and select **Save**.

It reads the page's own initiative, and each reader sees only the numbers they could already open, so somebody who can't open the project counts none of its tasks. While you're editing you see your changes straight away; everyone else gets them when the page next saves, within about half a minute. The widget's menu has **Configure** and **Remove**.

To make a widget taller or shorter, drag the bar along its bottom edge, or select the bar and press the up and down arrow keys. Double-click the bar to fit it to what it holds again.

In a Word, PDF or Markdown copy of a text document or a wiki, a table widget is a table of every row it holds, with its header row at the top of each page. A document exported on its own page, from **File** › **Export as** or **Send to…**, shows any other widget as a picture of it as you see it. Exported from anywhere else, a copy shows that widget's title.

## Give a document a theme

A theme is the document's colors and fonts together, so the newsletter looks like yours without setting every heading by hand.

1. Open the **Design** tab.
2. Point at a theme to see it on the document, and select the one you like.

**Colors** and **Fonts** change half of it at a time, and **Customize…** sets each color yourself: six accents, and under **More colors** the darks, lights and links. They are the same twelve colors Word, Excel and PowerPoint use, so a theme comes in with a Word or Excel file and goes out with one. **Save to my themes** keeps the result for your other documents and spreadsheets. **Brand**, the first one, follows your community's own colors.

A wiki has one theme for all its pages, so picking one on any page changes the lot.

## Set up the page for printing

A document has no page to start with: its text runs the width of the window. Set one up and the text sits on a page that size, as it will on paper.

1. Open the **Layout** tab.
2. Pick the **Paper size**, **Orientation** and **Margins**.

You see each page as its own sheet, and a new one starts when the text reaches the bottom. A heading stays with the text under it, and a table carries on from one page to the next between its rows, with its header row again at the top of each.

A PDF of the document comes out as you see it here, with its text the same size and its pages ending in the same places. A Word copy has the same paper, orientation and margins, but Word lays out the text itself, so its pages can end elsewhere. Sizes are in inches and paper starts as US Letter, or centimeters and A4 if the **Units** in your [preferences](../account/profile-and-preferences.md#preferences) come to metric.

- **Breaks** › **Page break** starts a new page, and **Column break** moves to the next column.
- **Hyphenation** › **Automatic** splits long words at the end of a line.
- The boxes beside them set how far a paragraph is indented on each side, and the space before and after it.

## Put a header, a footer or page numbers on every page { #headers }

What you write in a header or a footer shows on every page, so a printed page left on the copier still says whose it is.

1. Choose **Insert** › **Header** or **Footer**.
2. Pick one of the small pages. Each shows what you'll get: your community's name and icon, the file's name, or the page number.
3. Change anything you like, then press ++esc++ to go back to the text.

![A document's Insert tab with Header open on small pages, each showing a ready-made header](../../images/releases/document-headers.webp#only-light)
![A document's Insert tab with Header open on small pages, each showing a ready-made header](../../images/releases/document-headers.dark.webp#only-dark)

To write your own, choose **Edit header** or **Edit footer** in the same menu, or double-click the top or bottom of any page. It holds what the page does: words, pictures, tables, links. A tall one pushes the text down, up to a third of the page, and anything past that is cut off. **Remove header** and **Remove footer** take it off every page again.

**Insert** › **Page number** adds a number to the header or the footer and leaves what's already there. With the cursor in your text, **Page number at the cursor** puts one right there.

While you're writing in one, the **Header and footer** tab has the rest:

| Setting | What it does |
|---|---|
| **Different first page** | The first page gets a header and a footer of its own, or none, as a cover usually wants |
| **Different odd and even pages** | Left and right pages differ, as in a book |
| **Start at** | The number of the first page |

The file's name and the page numbers keep themselves right when you rename the file or add pages. Headers and footers print in a PDF and go along in a Word copy, and a Word file you turn into a document brings its own. In a PDF of a whole wiki, every page gets the ones from the first page that has any.

## Add a footnote { #footnotes }

For the source, the exception, or the aside that's too good to cut and too long to keep in the sentence.

1. Click where the number goes.
2. Choose **Insert** › **Footnote**.
3. Write the note. **Esc** takes you back to the text.

In **Page layout** the note is at the foot of the page its number is on, and in the other layouts it's after the text. Footnotes number themselves in the order they come, so you can move a paragraph and its notes go with it. Click a number to go to its note, and delete the number to delete the note.

PDF, Word and Markdown copies carry them, and so does a Word or OpenDocument file you turn into a document, whose endnotes become footnotes. A header, a footer or another footnote can't have one.

## Put today's date in a page

1. Choose **Insert** › **Blocks** › **Date & Time**.
2. Tick **Update automatically** if the date should always be today's. Leave it off and it stays the day you wrote it, which is what a letter wants.
3. Pick how it's written. Each choice shows the date as it will read.

A date that updates does so each time somebody opens the page or exports it.

## Change how a page looks to you

Everything in **View** is for your eyes only, except clearing a page's [guides](#guides), which clears them for everybody.

| Choose | To see |
|---|---|
| **Layout** | The document on its pages, text across the whole window (**Web layout**), a narrow column for reading (**Read mode**), or its [Markdown source](#see-a-page-as-markdown) |
| **Ruler** | A ruler above the text, in **Page layout** and **Web layout**, and one beside each page in **Page layout** |
| **Page grid** | Evenly spaced lines over each page, in **Page layout**. [Pictures and shapes line up with them](#line-things-up-on-a-grid). |
| **Guides** | The [guides](#guides) people put on the pages |
| **Snap to objects** | Pictures and shapes [line up with each other](#line-up) as you drag them |
| **Table gridlines** | Where the cells are in a table without borders |
| **Zoom** and **Page width** | Everything bigger or smaller |
| **Light or dark** | This document light or dark, whatever the rest of the app is |
| **Fullscreen** | Only the document. The arrows at the end of the top row do the same. |

Somebody who can only read a document still gets **View** and the **Find** box.

## Find and replace words

1. Type in the **Find** box in the top row, or press ++ctrl+f++ (++cmd+f++ on a Mac). On a phone, tap the magnifying glass.
2. Press ++enter++ to go from one match to the next.
3. To change them, choose **Tools** › **Find and replace**, type the new words in **Replace with**, and select **Replace** or **Replace all**.

The arrow in the box has **Match case**.

## Suggest changes instead of making them

Suggesting is for the edit you'd rather propose than make: the line edit on a friend's chapter, or the HOA newsletter where three people have strong feelings about one comma. You edit the way you always do, and every change waits, marked as yours, until somebody who can edit accepts or rejects it.

Anyone who can edit a text document or wiki page can suggest in it. In a document, **Live collaboration** has to be ticked, because suggestions live in the copy everyone has open.

1. Open the document, or open the page and select **Edit this page**.
2. Select **Editing** in the top row, then **Suggesting**.
3. Edit.

What you type shows in your color, underlined, and what you delete stays put, struck through. A change to how words look (bold and the like, their font, size, color or highlight) shows with a dotted underline. A change to a paragraph (its text style, alignment, indents, spacing or list) puts a bar at its edge. The card says what changed. A paragraph you split or join gets a ¶ where it happens. Each suggestion gets a card in the margin with your name on it. Delete words you suggested yourself and they just go. **Insert** keeps **Symbol** and **Comment**. Tables, links, pictures, code blocks, and the **Design** and **Layout** tabs wait until you switch back to **Editing**.

![A document being suggested in: a sentence added and a word taken away, with a card for each in the margin](../../images/releases/suggestions.webp#only-light)
![A document being suggested in: a sentence added and a word taken away, with a card for each in the margin](../../images/releases/suggestions.dark.webp#only-dark)

Pick **Viewing** under the same switch to read the document with typing off. It starts with the suggestions hidden, so you read it as it stands (a paragraph someone suggests turning into a list, or out of one, already shows that way), and **Review** › **Suggestions** brings them back. People who can only read the document are always in Viewing, and can turn them on under **View** › **Suggestions** whenever it holds any. They see the cards, but not **Accept**, **Reject** or the conversations.

### Accept or reject a suggestion

1. Select the suggestion in the text, or its card in the margin.
2. On its card, select **Accept** (the tick) or **Reject** (the cross).

To go through them in order, open the **Review** tab. **Next** and **Previous** pick a suggestion, and **Accept** and **Reject** settle the one you're on and pick the next. **Accept all** and **Reject all** settle every one. Accepting or rejecting is an edit like any other, so [version history](tools.md#version-history) puts it under your name, and the words a suggestion added under the name of whoever suggested them. On a narrow screen, tap a suggestion in the text to open its card.

### Talk about a suggestion

Select a suggestion and write in the box on its card. Only people who can edit the document see these conversations, and they stay out of the comments under it. A conversation stays with the document once its suggestion is settled, and comes back with it if you restore a version that still had it.

## Comment on words

A comment on words is for the question you'd otherwise scribble in the margin: is this the right date, does this paragraph say what we mean. It sits beside the words it's about, where the suggestions have their cards.

Anyone who can edit a text document or wiki page can comment on its words, in **Editing** or **Suggesting**. In a document, **Live collaboration** has to be ticked. People who can only read it don't see these comments, and keep the comments under the document.

1. Select the words.
2. Select **Review** › **Comment** or **Insert** › **Comment**, right-click and pick **Comment**, or press Ctrl+Alt+M (⌘+Option+M on a Mac).
3. Write in the card that opens in the margin and send it. **Discard** on the card lets it go instead.

The words are highlighted while the conversation is open. Select them, or their card, to read the whole conversation and reply. The card you pick lines up with its words, and the others make room around it. On a narrow screen, tap the highlighted words to open the card.

**Resolve** on a card closes its conversation: the highlight and the card go away, and the document itself isn't edited. **Review** › **Resolved comments** brings the resolved ones back, each with **Reopen**, and **Next** and **Previous** beside it go from one comment to the next.

If the words are deleted, the conversation stays open at the top of the margin with the words quoted. Undo, or restoring a version that had them, puts it back beside them. Words you copy paste without their comments.

??? techspec "How suggestions are kept"
    A suggestion is state on the text it marks (`suggestion`: its id, `insert`, `delete` or `format`, who made it and when, and the format and style the words had, `was` and `wasStyle`), or on the block after a paragraph break it adds (`split`) or takes away (`join`). A change to how a block looks is kept beside that (`restyled`, with what each thing it changed `was`). It travels with the document's live copy and is kept in its history. The document's saved content, which search, exports, AI summaries, plug-ins and the API read, is the document with every suggestion left out. A write of that content through the API keeps the suggestions in the paragraphs it leaves alone, and the paragraphs it changes take the words as written; `replaces_suggestions` makes it replace them all, as restoring a version does. A conversation is made of comments said to the document's editors (`audience` `editors`, with the suggestion's `suggestion_id`); the database lets only people who can edit the document read or write them, and `GET /comments/?audience=editors` lists them. A comment on words is one of those conversations: the words carry its id in a list (`comments`) beside their suggestion, which the saved content leaves out too, and its first comment holds the words as they were (`quote`) and when it was resolved (`resolved_at`). Words are highlighted only while their conversation is open, so resolving one changes the comment and never the document.

## Jump around a long document

**View** › **Show contents**, in a text document, lists its headings, nested the way you wrote them. Pick one and the page scrolls there, and the list marks where you are as you read. It stays open or closed the way you last left it. On a phone it opens over the document.

A wiki page lists its headings in the page tree instead. See [Wikis](wikis.md).

## See a page as Markdown

**View** › **Layout** › **Markdown source** turns the whole page into its Markdown text, and **Web layout** turns the text back into a page. To bring in Markdown from somewhere else, turn the page into Markdown, paste it in, and turn it back. The keys for bold, italic and the rest write their marks there, and ++enter++ goes on with a list.

Whatever you leave alone in the Markdown comes back exactly as it was, with its colors, cell borders, picture sizes and widgets. A paragraph, table or picture you change there is read from its Markdown, so it keeps what Markdown can say (bold, links, headings) and loses the rest.

It's greyed out while the page holds suggestions, because Markdown has no way to write one down. Accept or reject them first.

??? techspec "How the editor writes things in Markdown"
    Everything round-trips: callouts are written as Obsidian and GitHub write them (`> [!warning]`, `> [!warning]-` when folded), merged table cells as MultiMarkdown does (`||` and `^^`), columns as Pandoc fenced divs (`:::: {.columns}`), a drawing as its scene in an `excalidraw` code block, a `#` link as `[[task:12|Roll call]]`, a smart chip as `[[task:12:status|Roll call]]`, an embed as `![[task:12|Roll call]]` and a mention as `@[](4)`. An export to Markdown keeps each drawing's scene; Word and PDF exports leave drawings out.

## Dictate, import or start over

- **Tools** › **Dictate** (where your browser can do it) types what you say, until you select **Stop dictating** in the top row.
- **File** › **Import…** loads a document you exported as **Importable file (.json)** back into the page.
- **File** › **Clear document…** empties the page, after asking. **Undo** brings it back.

To read without typing by accident, switch to **Viewing** (see [Suggest changes](#suggest-changes-instead-of-making-them)).

The count under the text shows how many characters and words there are. Under a post, it shows how many of its 10,000 characters are left.

## Get help writing from AI

Where your community has AI switched on, select some text for **Writing help** (**Rewrite**, **Shorten**, **Fix spelling and grammar**, **Translate…**), or type `/` and pick **Write more**, which carries on from where your cursor is. The **Tools** tab has all of it, with **Summary** beside it. Nothing goes in until you choose **Insert** or **Replace**. See [AI features](../account/ai-features.md).

## Mention people and link to things

Type `@` for a person, `#` for anything in the initiative, and `[[` to link to a tool or make one on the spot. Or choose **Insert** › **Smart link**, then **Mention someone** or **Link an item**. They work in the Markdown source too, and write the Markdown for you. See [Mentions & links](mentions-and-links.md).
