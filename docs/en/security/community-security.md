---
icon: lucide/key-round
---

# Your community's sign-in and security

The **Security** tab in **Community Settings** decides how members sign in and what terms they're held to. It's for communities that answer to an IT department, a parent organization or an auditor. Most never need it.

## Who can change these settings

Only the community's [superadmin](../guides/communities.md) sees the tab, and whoever runs the server decides which half of it a community gets. A platform operator or owner opens **Operator Dashboard → Communities**, selects **Manage** beside the community, and turns on either option under **What it decides for itself**:

| Option | What it opens |
|---|---|
| **Its own sign-in** | **Sign-in providers**, **Group rules**, and the **Members** and **Guests** sign-in requirements. |
| **Its own security standard** | **Second factor**, **Sign in again every 12 hours**, **Longest guest stay**, the **Privacy** switches, and the **API access** column in **Users**. |

On Initiative Cloud, either option may not be available on some plans. With neither option, the tab doesn't appear. The **Guests** and **Longest guest stay** rows appear only while the community can have guests, and **Second factor** only while the server offers one.

## Connect your sign-in provider

Whoever runs the server registers the identity providers (see [Single sign-on](../running-a-server/single-sign-on.md)). A community connects to one of them and says whose accounts on it count as its own. A connection that doesn't say admits nobody, because a provider such as Google vouches for anybody who has an account there.

| Whose accounts count as yours | Claim it reads | Values look like |
|---|---|---|
| **Google Workspace domain** | `hd` | `example.com` |
| **Microsoft Entra tenant** | `tid` | your tenant ID |
| **Group membership** | `groups` | a group name |
| **Domain** | `domain` | `example.com` |
| **Another claim…** | a claim you name | its values |

Matching ignores capitals, and any one value is enough.

To connect a provider:

1. Open **Community Settings** and select the **Security** tab.
2. Select **Connect a provider**, or **Set up sign-in** if nothing is connected yet.
3. Under **Which way in**, pick the provider your members already sign in with.
4. Under **Whose people**, choose an option in **Whose accounts count as yours**, type the **Values that count**, and select **Next**.
5. Under **Where they land**, turn on **Join them to this community** if people who count as yours should join when they first sign in.
6. Optionally, fill in **A first group** and choose what its people join as.
7. If the wizard asks **Do we insist**, tick **Require members to arrive through this provider** to make it the only way in.
8. Select **Connect provider**.

The provider's button appears on your community's sign-in page. Nobody already in the community is signed out.

**Join them to this community** waits until whoever runs the server agrees that the domain or tenant you named is yours. Until then, the connection admits people who match, and they join by invitation. Turning the switch off, or disconnecting the provider, removes nobody.

**Member sign-in link** is an address that offers your providers and brings people straight into the community. It grants nothing on its own and doesn't expire.

A connection marked **From your server** is the server's default for that provider, and applies until you select **Make it ours**, which makes it a connection of your own to edit. **Join them to this community** is never part of a default. **Turn off** pauses a connection of your own, and **Turn on** resumes it.

## Where your people land

If your provider reports which groups somebody is in, group rules say what those groups mean here. A rule names one group, whether its people join as a member or an admin, and optionally an initiative and role to start with.

To add a rule:

1. Open **Community Settings** and select the **Security** tab.
2. Under **Group rules**, beside **Where people land**, select **Add**.
3. Choose the **Provider**, and type the **Group** exactly as your provider spells it.
4. Under **They join as**, choose **a member** or **an admin**.
5. To start them in an initiative, choose it under **And start in**, then choose a role under **In that initiative, as**.
6. Select **Add a rule**.

The rule takes hold the next time somebody in that group signs in through that provider.

- Rules apply only to people the connection counts as yours.
- Rules are checked at each sign-in through that provider, and about every 15 minutes in the background for accounts whose provider gave Initiative a refresh token. Lose the group and the next check takes away what the rule gave.
- A rule releases only what it gave. Memberships and roles somebody gave by hand are left alone. Removing a rule releases what it gave at the next check.
- No rule gives or takes the superadmin seat.

**Custom roles · the first match decides** gives a [custom role](../guides/communities.md) to whoever signs in carrying a group. Select **Add role rule**, choose the provider, the group and the **Custom role**, and save. The first rule that matches decides, so use the arrows to put the more specific groups first.

**Rules from your server** are written by whoever runs it, and listed read-only under your own. They apply once your connection has **Let your server place people** ticked in its menu, or when the server applies its rules to every community.

!!! warning "A provider that reports no groups"
    Rules for a provider the server hasn't told where to find groups never run. They show **No groups reported**.

## The sign-in requirement

**Members** under **Sign-in rules** says what members need before they can open the community:

- **Any signed-in account**, the default: members sign in however the server allows.
- **Through our providers**: only a sign-in through the provider you pick counts, or through **Any of our sign-in providers**. 
- **Also require a passkey**: members must have signed in with a passkey, or presented one, in the current session.

To require your provider:

1. Open **Community Settings** and select the **Security** tab.
2. Under **Sign-in rules**, select **Change** beside **Members**.
3. Choose **Through our providers**, then pick a provider or **Any of our sign-in providers**.
4. To ask for a passkey too, tick **Also require a passkey**.
5. Read **When you save**, which counts the members who haven't signed in that way yet.
6. Select **Save requirement**.

You have to meet a requirement yourself before you can save it, and the dialog lets you do it there. Nobody is signed out when you save. Members who came in another way are asked the next time they open the community, and the database checks it on every request.

**Guests** takes the same choices for [guests](../sharing/guests.md). You don't have to meet that one yourself.

## Second factor

**Second factor** set to **Required in each session** means everybody who opens the community, guests included, presents an authenticator code or a passkey in each session. They can add one without signing out. You need one of your own before you can turn it on.

Where the server already asks every account for one, the row shows **Set by your server**.

## Session length

**Sign in again every 12 hours** holds your members to a session of at most 12 hours. If the server's own limit is shorter, the shorter one applies.

The same switch ends a session nobody has touched for 15 minutes, or sooner if the server sets a shorter idle limit. A tap, a click, a key press or a scroll counts, and so does bringing the app back into view.

It applies to your members in every community on the server, in a browser and in the apps. The idle limit takes hold the next time the app renews somebody's session, and the 12 hours at their next sign-in.

To turn it on:

1. Open **Community Settings** and select the **Security** tab.
2. Under **Sign-in rules**, select **Change** beside **Sign in again every 12 hours**.
3. Choose **Sign in again every 12 hours**.
4. Select **Save**.

## API access

[Personal API keys](../account/api-keys-and-integrations.md) are how members reach Initiative from scripts, integrations and MCP clients, and an AI assistant a member signs in counts as one. Every member's keys work in your community until you turn them off for that person.

To stop one person's keys reaching your community:

1. Open **Community Settings** and select the **Users** tab.
2. Find the person, and turn off their switch in the **API access** column.

None of that person's keys reach your community after that, including ones they already have. The keys keep working in their other communities, and turning the switch back on restores them here.

## Longest guest stay

**Longest guest stay** caps how long a guest invitation or extension can run, in days. Guests already in the community keep their end date. Leave it blank to use the server's limit, which is also the most you can set.

## What notifications carry

The **Privacy** section has three settings for what leaves the app about this community:

| Setting | What it does |
|---|---|
| **Phone and desktop notifications** | Off, nothing about this community is sent to a phone or the desktop app. |
| **Email notifications** | Off, nothing about this community is sent to a mailbox. |
| **Hide notification details** | **Everything** makes every notification that leaves the app say only what kind of thing happened. **Only what I choose** does that for what you tick. |

Whoever runs the server answers the same three questions for every community, and **the stricter answer applies**.

With details hidden, a mention reaches a phone or mailbox as *"You were mentioned or answered"* with *"Open Initiative to see where."* The bell inside the app shows everything either way.

**Only what I choose** lists the community's initiatives and two more boxes:

| Tick | To hide the details of |
|---|---|
| An initiative | Notifications about anything in it. |
| **Community notices** | Notices about the community itself, like who joined or asked to join. |
| **Community-wide plug-ins** | Notifications about anything in the plug-ins the whole community uses, like its calendar or contacts. |

Phone widgets follow the same setting, and leave out whatever it hides.

Sign-in codes, password resets and other notices about somebody's own account are sent whatever these switches say. Members keep their own [notification settings](../guides/notifications.md), and no switch here turns a channel on for somebody who turned it off.

## AI features

**AI features** decides where AI reaches in this community: the app's own AI features, members' [personal API keys](../account/api-keys-and-integrations.md), and the AI assistants they connect.

| Choice | AI reaches |
|---|---|
| **Off** | Nothing. Nothing in this community is sent to an AI provider, and keys and assistants can't reach it at all. |
| **Every initiative** | Every initiative, new ones included. |
| **Only the initiatives I choose** | The initiatives you tick, and none of the community's own content, like its calendar or contacts. |

An initiative's managers can also [keep AI out of their own initiative](../guides/initiatives.md#keep-ai-out-of-an-initiative). See [AI features](../account/ai-features.md).

## Ranking search by engagement

**Rank search by engagement** puts what more members have recently opened or worked on a little higher in search, the command palette and pickers, and lists the people who changed the most in an initiative this week first in **Send to…**. It reorders results and never adds one.

It uses a rough level for each item, which names nobody and holds no count. See [What Initiative keeps about use](data-and-compliance.md#what-initiative-keeps-about-use). Turn it off and the levels are deleted at the next hourly pass. Whoever runs the server can turn it off for every community.

## Turning something off

Turning something off destroys nothing, and turning it back on picks up where it was.

- **Disconnect** a provider and its button comes off your sign-in page. Nobody is signed out or removed. If a requirement names it, you lift that first.
- Turn off **Sign in again every 12 hours**, and a session already held to 12 hours keeps that limit until it ends.
- If whoever runs the server takes away **Its own sign-in** or **Its own security standard**, that half of the tab closes and its settings stop applying, but stay saved. A requirement to arrive through your providers stays in force, and so do your connections and group rules.

??? techspec "What each control is"

    **The two options** are community rules set by the deployment: `community_sign_in` (**Its own sign-in**) and `security_standards` (**Its own security standard**). Every community rule names the option it needs, and every point that enforces one asks whether the community holds it. Taking an option away leaves the rule's row in place.

    **The sign-in requirement** is a rule per community for members (`auth_policy`) and one for guests (`guest_auth_policy`): open, or required, naming a provider and the methods a session must carry (`sso`, `totp`, `passkey`). `password` and `email_otp` are refused by a database constraint. It's enforced at the gate every community request passes, which answers with a step-up challenge, and again in the database's row-level security. The provider part applies whatever options the community holds, and the passkey part only while it holds `community_sign_in`.

    **The security standard's settings** are rules that need `security_standards`: `require_second_factor`, `enforce_compliance_session`, `allow_push_notifications`, `allow_email_notifications`, `redact_notification_content`, `redact_community_notices`, `redact_community_plugins`, `allow_ai`, `allow_engagement_ranking`, `guest_max_days`, and `api_keys`, which is set per member.

    **Only what I choose** is stored as one `redact_notification_content` row per ticked initiative (`community_rules.initiative_id`), beside the on/off rules `redact_community_notices` and `redact_community_plugins`. A digest's push is hidden when any line it gathers is. Where whoever runs the server sets `redact_notification_content` for the community, that row decides and the ticks are ignored.

    **Engagement ranking** is read with the server's own switch by the hourly pass. Each person counts once per item, at their weightiest engagement: an open counts 1, or half that when it came from search or the activity feed, and a change counts 2. Engagement halves in weight every two days over a seven-day window. An item needs three different people before it has a level, which is `floor(log2(1 + score))`, capped at 7. A search match's rank is multiplied by `1 + 0.1 × level`. Levels sit in each community's own schema and are read through the same per-item gate as the item. Plug-ins can't read them.

    **Session length** is twelve hours, `min()`-ed with the server's `session_max_hours`. Sessions come under it at their next sign-in, in a browser and in the apps alike. The idle limit is fifteen minutes, or the server's `session_idle_minutes` if shorter. Each renewal of the session counts it again from the person's last input.

## Related

- [Single sign-on](../running-a-server/single-sign-on.md): for whoever runs the server and registers the providers.
- [Two-factor authentication](../account/two-factor-authentication.md) and [Passkeys](../account/passkeys.md): what you're asking members for.
