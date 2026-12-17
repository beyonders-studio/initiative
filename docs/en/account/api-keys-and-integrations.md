---
icon: lucide/key-round
---

# API keys & integrations

Most people never need this page, and that's a fine way to live. It's for connecting Initiative to a script, another tool or an AI assistant. An **API key** lets software act as you, within the limits you give it. Writing that software yourself? The [developer site](https://beyonders-studio.github.io/initiative/developers/) has the API in full.

!!! tip "Treat an API key like a password"
    Anybody holding your key can do what it allows, as you. Keep it out of shared chats and public code, and delete the ones you've stopped using rather than leaving them lying around being technically valid.

## Make an API key

1. Open **My Settings › Security**.
2. Under **API keys**, select **New API key**.
3. Type a **Key name** you'll recognize later, like `weekly-report-script`.
4. Under **Community access**, pick the one community the key needs, or leave **All my communities**.
5. Set an **Expiration (optional)** for anything temporary.
6. Tick **Read-only** unless the key has to change things.
7. Select **Generate API key**.
8. Select **Copy**, then **Done**.

The key is shown once, at step 8. Lost it already? No drama: delete it and make another. A read-only key limited to one community is the safest kind there is: it can't change anything, and it can't see any other group's data.

A community missing from **Community access** doesn't accept your personal keys. Its superadmin can switch [API access](../security/community-security.md#api-access) off for a member, where the community has its own security standard.

![The Generate an API key dialog, with Key name, Community access, Expiration and Read-only](../images/account/api-key.webp#only-light)
![The Generate an API key dialog, with Key name, Community access, Expiration and Read-only](../images/account/api-key.dark.webp#only-dark)

## Check your keys

**My Settings › Security › API keys** lists each key with the first characters of its secret (never the whole thing), when it was made, when it was last used and when it expires. Labels say what it can reach:

| Label | Meaning |
|---|---|
| **Full access** | Reads and writes in every community you're in |
| **Read-only** | Reads only |
| **Community:** and a name | Only that community |
| **Subscription link** | A calendar feed link (below) |
| **Expired** | Past its expiration date |
| **Disabled** | Switched off for good (below) |

**Last used** updates at most once an hour, so a key used a minute ago may say an earlier time.

## Delete a key

1. In **My Settings › Security**, select **Delete** beside the key.
2. Select **Delete** to confirm.

Anything that uses the key stops working straight away. Keys can only be made and deleted from a signed-in browser or app, never with another API key.

## Why a key says Disabled

A key is switched off, and stays on your list marked **Disabled**, when:

- you change, reset or remove your password, or set one with a recovery code;
- you select **Sign out everywhere** after a [This wasn't me](sign-in-and-security.md#this-wasnt-me) email;
- a member of the platform's staff revokes your keys.

A disabled key never comes back on, so make a new one. **Sign out everywhere else** and turning off two-factor authentication leave keys alone.

Some situations stop a key working without disabling it, and it works again when they end:

- your account is suspended or deactivated;
- your server requires a second factor and you haven't [set one up](two-factor-authentication.md), because a key can't type a code;
- a community has switched off your API access, or asks for a second factor or its own sign-in provider each session, which a key can't answer;
- a community has kept AI out of it, or of some of its initiatives: a key counts as AI, so it reaches only the initiatives AI may (see [AI features](../security/community-security.md#ai-features)).

## Calendar subscription links

When you [subscribe to a calendar](../guides/calendar.md#subscribe-from-another-calendar-app) from another calendar app, Initiative makes a read-only key that only works for that one calendar's feed, labeled **Subscription link**. To replace the link, select **Get a new link** beside it; the old link stops working. **Delete** removes it, and leaving the community removes it too.

## Connect an AI assistant

Initiative can talk to AI assistants through the **Model Context Protocol** (MCP), so an assistant can do things like "list my projects", "add a task to the Auth project" or "what changed in the budget doc this week". The same access rules as everything else apply: an assistant reaches only what you could reach.

It's off unless whoever runs your server turns it on.

### Sign the assistant in

1. In your assistant, add a connector or MCP server with your server's address followed by `/api/v1/mcp`, like `https://initiative.example.com/api/v1/mcp`.
2. The assistant sends you to Initiative. Sign in if you aren't already.
3. Initiative names the assistant and the site you'll go back to. If that's where you started, select **Allow**.

The assistant now works as you in every community you're in. It can read, create and edit things, move a task between statuses, tick off checklist items and link two things together. It can't delete or archive anything, change who something is shared with, run Initiative's AI features or touch your account settings. Keep your assistant asking before each change.

It stays signed in until you [sign it out](sign-in-and-security.md#where-youre-signed-in), where it's listed under **AI assistants**, or until the browser sign-in you allowed it from runs out, whichever comes first. Connect it again after you next sign in. A community that switches off your API access shuts it out of that community, and its [AI features](../security/community-security.md#ai-features) setting keeps it out of the initiatives AI may not reach.

### Use an API key instead

An assistant that can't sign in, or one you want to hold to less, can use one of your API keys instead:

- With a **Read-only** key, the assistant can read but every change it tries is refused.
- With a full-access key, it can do what a signed-in assistant can.

A read-only key limited to one community suits an assistant you only want reading.

Connecting a client, and every tool an assistant gets, are on the developer site's [MCP](https://beyonders-studio.github.io/initiative/developers/api/mcp/) page.

## Get told when something changes (webhooks)

A webhook tells another service when something changes in a community: a task moved, an event was added, a file went in the trash. You give Initiative an address, it sends a short note there after each change, and your service reads the details back with an API key.

Webhooks are set up through the API, with a key that isn't **Read-only**; a read-only key can list them.

- **They belong to the community**, not to whoever made them, and keep running after that person leaves.
- **Anyone in an initiative** can set one up for that initiative, and change or remove it. A webhook covering the whole community is for its admins, or a custom role given the **Webhooks** job.
- **The note says what changed, never what it now says**: which item, and which fields. Your service reads the item back through the API, where it sees exactly what its key may see.
- **A delivery your service doesn't accept is tried again** for a little under two hours, and later changes wait behind it so everything arrives in order. After the last try it's set aside and counted in `dead_letter_count`. Anything above zero means the receiving end wants a look.

Setting one up, the events and what a delivery holds are on the developer site's [Webhooks](https://beyonders-studio.github.io/initiative/developers/api/webhooks/) page.
