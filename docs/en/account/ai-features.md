---
icon: lucide/sparkles
---

# AI features

Initiative has optional AI help for the dull parts: drafting a task description, breaking a task into steps, summarizing a long document or what changed in it, catching you up on what happened while you were away, writing a dashboard's query, and tidying the sentence you've rewritten four times.

It's off unless somebody deliberately switches it on, and it only runs when you press a button. Nothing writes itself while you're making coffee. If you don't see the sparkle buttons below, AI isn't on in your community, and everything else in Initiative works exactly the same without it.

There's nothing for you to set up. Whoever runs your server, or your community's superadmin, picks the AI provider and pays for it; see [Who switches AI on](#who-switches-ai-on).

## Have AI draft a task's description

1. Open the task.
2. Select **AI Generate** beside the description.
3. Read what it wrote, and edit it like anything else you'd typed.

The draft goes into the description box. **Undo suggestion** puts back whatever was there before. AI writes from the whole task, not just its title: its checklist, its project, the unfinished tasks linked to it, and its comments, newest first. When a long comment thread doesn't all fit, the message after it says how many comments it read, so the draft that ignores what Priya said on Tuesday comes with a reason.

## Have AI suggest a checklist

1. Open the task.
2. Select **AI Generate** beside **Checklist**.
3. In **AI-generated checklist**, untick any step you don't want.
4. Select **Add Selected**.

Nothing is added until you select it. AI reads the task the same way as for a description, so you won't be offered "Book the hall" if it's already on the list.

## Summarize a document or wiki page

1. Open the document or wiki page.
2. Select **Summary**, the sparkle button at the top of a wiki page, or choose **Tools** › **Summary** in a document.
3. Select **Generate Summary**.

The summary writes itself in as you watch, from the page as it reads right now, including whatever a colleague typed ten seconds ago. **Copy summary** copies it, and **Regenerate summary** writes a fresh one. Ask again before anything on the page changes and you may get the same summary back straight away, without asking AI again. A very long page may not all fit; the summary then says how much of it was read. The bylaws' appendices will survive being left out.

Summaries work on documents written in Initiative. An uploaded file such as a PDF can't be summarized.

## Summarize what changed between two versions

Somebody spent the weekend on the grant application and you'd like to know what they did before Monday's call. If you can edit a document or wiki page, AI can sum up the changes between any two of its versions.

1. Open the document or wiki page.
2. Select **More actions**, then **Version history**, and pick a version.
3. Turn on **Show changes**, and pick the version to compare with under **Since**.
4. Select **Summarize changes**.
5. Select **Summarize changes** again in the panel that opens.

When somebody else changed a page since you last opened it, **See changes** above it opens the same comparison, so the button is right there. Only the parts that changed are sent, with a couple of lines around each, along with the names of whoever saved the versions in between. The summary can say who worked on it, and the colors in the comparison show which change is whose.

## Catch up on what changed

**Catch me up** is on your community's home page and at the top of each project.

1. Select **Catch me up**.
2. Select **Catch me up** again in the panel that opens.

You get a short summary of what changed since you were last there, reading only things you're allowed to open. It names the fields people edited, and on things you can edit it also says what each one went from and to, so you hear that the field trip moved from Friday to the following Wednesday rather than just that it moved. It goes back a week at most, and says where it started. If nothing happened, it says so and sends nothing anywhere, which is the cheapest answer AI will ever give you.

## Get writing help in a document

In any document, wiki page or post:

1. Select the text you want help with.
2. Select the sparkle button (**Writing help**) in the toolbar above it, or open the **Tools** tab.
3. Pick **Rewrite**, **Shorten**, **Fix spelling and grammar** or **Translate…** and a language.
4. Read the suggestion that appears under your text.
5. Select **Replace** to swap it in, **Insert below** to keep both, or **Discard**.

To have AI write the next few sentences from where your cursor is, type `/`, pick **Write more**, then select **Insert** or **Discard**.

Nothing in the document changes until you pick. Only your selection and the text around it are sent. If somebody else edits the same sentence while the suggestion is being written, **Replace** steps aside so it doesn't flatten their change; **Insert below** still works, and the two of you can sort it out from there.

## Have AI write a dashboard query

On a dashboard you can change, open a widget's **Configure**, type what it should show into the box above **Build** and **SQL**, and select **Write query**. [Dashboards](../guides/dashboards.md#have-ai-write-the-query) walks through the rest.

AI is sent the names of your community's tables and their columns, what you typed, and any SQL already in the box. It writes the query from those names alone, without reading any of your data. Before you see the query, Initiative checks it the way the SQL box does, and hands any problem back to AI to fix.

## What gets sent to the AI provider { #the-privacy-bit-which-is-genuinely-worth-reading }

AI features work by sending text to whichever provider your community uses: a task with its comments and linked tasks, a document, the parts of a document that changed between two versions, the changes for Catch me up, your question about a dashboard. Only things you can open yourself are ever sent. That text leaves your server and goes to that company, under its terms.

This is the one place in Initiative where your work deliberately goes somewhere else, so here it is plainly:

- **The Initiative project never trains on your content**, and has no way to. See [What leaves the server](../security/data-and-compliance.md#ai).
- **What the provider does with it is between your server and that provider.** Some train on what they receive, some don't, and some let you choose. We can't promise on their behalf.

That's why every AI feature waits for a button press, and why AI can be switched off entirely.

!!! tip "Want the text to stay home?"
    Whoever runs your server can use a provider that runs on their own machine, such as Ollama or an OpenAI-compatible server like vLLM. The text never leaves your network, so there's no third party's terms to read. If your group's work is the kind you wouldn't hand a stranger, ask for this.

## Who switches AI on

Whoever runs the server turns AI on for the whole server, with **AI features** under **Platform Settings › Integrations**. Until they do, no AI feature runs anywhere and nothing goes to any provider.

Once it's on, two kinds of AI can serve a community:

| Whose | Who sets it up, and where | Who pays |
|---|---|---|
| **The platform's** | Whoever runs the server, under **Platform Settings › Integrations** | Whoever runs the server, or the account on a connection given to your community |
| **Your community's own** | Your community's superadmin, under **Community settings › Integrations** | Your community |

Whoever runs the server decides which of the two each community gets, from that community's **Manage** sheet in **Operator dashboard › Communities**. **Platform AI** starts on for every community. **Its own AI connections** starts off, until they turn it on for yours. See [what they decide per community](../running-a-server/platform-roles.md#what-you-decide-per-community).

When a community has both, its members use the community's own default connection, as long as it has one that's turned on with a model picked. Otherwise they use the platform's. A connection of yours that starts failing isn't swapped for the platform's: it shows **Failing since** until somebody sorts out the key.

Both kinds are made of connections, each a provider, a model and usually a key:

| Provider | Notes |
|---|---|
| OpenAI, Anthropic, Google Gemini, DeepSeek, Groq, xAI, Together AI, OpenRouter | Hosted services. Each needs an API key from that company. |
| **OpenAI-compatible server** | Anything that speaks the OpenAI API at the address you give, up to `/v1`: vLLM, llama.cpp, LM Studio, LocalAI, or a gateway. The key is optional. |
| Ollama | Models on a machine the server owner runs. Only the server owner can add one. |

### Set up an AI connection

Whoever runs the server sets up the platform's. A community's superadmin sets up the community's own, once whoever runs the server turns on **Its own AI connections** for it.

1. Open **Integrations** in **Platform Settings** or **Community settings**.
2. Select **Add connection**.
3. Give it a **Label**, and choose the **Provider**.
4. Fill in the **API key**, and the **Base URL** for a server of your own.
5. Type a **Model** name, or leave it for now.
6. Select **Test** to check it answers.
7. Select **Save connection**.
8. If you left the model empty, select **Edit** on the connection and pick one from the provider's list.

A connection marked **Needs a model** does nothing until somebody picks one. With several connections, members use the one ticked as **Default connection**. Whoever runs the server can give one of the platform's connections to particular communities under **Communities**. They use it on its key and nobody else does, which suits a company where each department pays from its own account. When a provider starts refusing requests (out of credit, a spending limit reached, a key withdrawn), the connection says **Failing since** and why.

### Use only your community's own AI

A superadmin can stop their community using the platform's AI. No plan is needed for this one.

1. Open **Community settings › Integrations**.
2. Turn off **Use the platform's AI**.

From then on, your community's requests go only to its own connections. With none of its own, AI features don't run there. The switch shows only while the server offers its AI to your community, and it shows **Set by your server** where the server has decided for you.

### Switch AI off for one community

Where your server gives a community its own security settings, its superadmin can switch AI off there alone, with **AI features** under **Community settings › Security**. Off, nothing from that community goes to any provider, whatever the server offers, and personal API keys and AI assistants can't reach it. The legal team's notes stay the legal team's.

**Only the initiatives I choose** lets AI into the initiatives ticked there and nowhere else, and an initiative's managers can keep AI out of theirs with **Allow AI** in its **Details**. See [AI features](../security/community-security.md#ai-features) in community security.
