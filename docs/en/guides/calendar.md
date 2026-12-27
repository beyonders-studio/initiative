---
icon: lucide/calendar-days
---

# Calendar & events

The calendar is for things that happen at a time: practices, rehearsals, shifts, the game, and the annual meeting nobody wants to attend but everybody has to.

Tasks have dates too, and they show on the calendar beside events. The difference is that a task is something you do and an event is something you show up to, which some weeks is the more restful of the two.

An initiative can hold several calendars (games, practices, the snack schedule), and each has its own color and its own sharing. Events live in a calendar and take its color.

## Turn on the calendar

The calendar is off in a new initiative. An initiative manager switches it on:

1. Open **Initiative settings**.
2. On the **Details** tab, find **Tools**.
3. Turn on **Calendar**.

A **Calendar** tab appears in the initiative. Turning it off later hides it without deleting anything.

## Make a calendar

Making one takes a role in the initiative that can create calendars. If you don't see **New Calendar**, ask an initiative manager.

1. Open the initiative's **Calendar** tab.
2. Select the title at the top (it says **All calendars** or a calendar's name).
3. Select **New Calendar**.
4. Type a **Calendar name**, and a description if you like.
5. Pick a **Color**.
6. Optional: open **Advanced options** to choose who can see it.
7. Select **New Calendar**.

## Add a calendar of public holidays

Initiative ships with calendars of public holidays for the US, Canada, the UK and Australia. On the **Calendar** tab, open **More actions** and select **Browse the marketplace**. [Add a calendar of public holidays](plugins-and-marketplace.md#adding-a-calendar) has the steps.

## Add an event

Adding an event takes edit access to a calendar. If you can see a calendar but can't add to it, ask whoever owns it.

1. Open the initiative's **Calendar** tab.
2. Click the day or time slot it happens in, or select **Create Event**. On a phone, the **+** at the bottom does the same.
3. If there's more than one calendar, pick the **Calendar**.
4. Type a **Title**.
5. Set the **Start** and **End**, with their times, or tick **All day**.
6. Fill in whatever else you need: **Location** (a place or a link for anything online), **Description**, **Repeat**, **Attendees** and tags.
7. Select **Create Event**.

![The Create Event dialog, with the title and description on the left and the dates, repeat and location on the right](../images/tools/new-event.webp#only-light)
![The Create Event dialog, with the title and description on the left and the dates, repeat and location on the right](../images/tools/new-event.dark.webp#only-dark)

You're added as an attendee, and anyone else you added is invited (see [Invite people](#invite-people-to-an-event)). The initiative can [require](layouts.md#required-fields) some fields of every event, a location say; then **Create Event** waits until they're filled.

To change an event later, open it and change any field on its page. Each saves as you go. To delete one, open it, select **More actions** (the **⋯**) › **Delete Event**, and confirm. It goes to the trash, and attendees who hadn't declined hear that it's canceled.

![An initiative's calendar in Month view, with its events and dated tasks](../images/tools/calendar.webp#only-light)
![An initiative's calendar in Month view, with its events and dated tasks](../images/tools/calendar.dark.webp#only-dark)

## Make an event repeat

1. Open the event, or start a new one.
2. Under **Repeat**, pick **Daily**, **Every weekday (Mon–Fri)**, weekly, monthly or annually on that date, or **Custom…**.
3. For **Custom…**, set the **Frequency**, how often (**Repeat every**), which days, and when it **Ends**: **Never**, **On date**, or **After number of occurrences**.
4. On an event that already exists, select **Save**.

**Custom…** covers the awkward ones: the second Tuesday, the last Friday, the first weekday of the month, the 1st and the 15th. The form lists the next few dates under **Next:**, so you can check it means what you meant before twelve people show up on the wrong Tuesday.

Every date shows on the calendar, and every date sends its own reminder.

## Change or delete one date of a repeating event

Change, move or delete a repeating event, on its page or by dragging it on the calendar, and Initiative asks which dates you mean:

| Choice | What changes |
|---|---|
| **Just this event** | This date only. The rest carry on as they were. |
| **Events after this point** | This date and everything after it. Earlier ones stay as they happened. |
| **All events in the series** | Every date. |

Pick one and select **Save** (or **Delete**).

A date changed on its own says "One occurrence of a repeating event." at the top, with **Open the series** to get back to the rest. To change one date in several ways, open it from the calendar and select **Change just this occurrence** under **Repeat**.

## Skip a date, bring it back, or add one

Open the series (the event itself, not one of its dates):

- To skip a date, open it from the calendar, select **More actions** › **Delete Event** and pick **Just this event**. The series lists it under **Skipped dates**, with **Restore** beside it, for when the canceled practice turns out to be happening after all.
- **Add a date** puts in a one-off, like the bonus practice the week before the big game. Pick the date and time and select **Add a date**. It's listed under **Extra dates**.

## Take one date out of the series

To lift one date out entirely, so it becomes an ordinary event with everything it had:

1. Open the date from the calendar.
2. Open **More actions** (the **⋯**).
3. Select **Make this its own event**.

The series skips that date from then on.

## Move an event by dragging

Drag an event to another day in the **Month** or **Week** view, or to another time in the **Day** view. It keeps its length. A repeating event asks which dates you mean. Dated tasks drag the same way.

## Duplicate an event

1. Open the event.
2. Open **More actions** (the **⋯**).
3. Select **Duplicate**.

The copy invites the same people afresh. On a repeating event opened at one of its dates, Initiative asks whether you mean that date, which becomes an event of its own, or the whole series, which brings along the dates you changed on their own.

## Invite people to an event

Inviting takes edit access to the event.

1. Open the event.
2. Under **Attendees**, select **Add attendee**.
3. Pick the people.

Each person gets an invitation in the bell, and by email or push if they've left those on (**Assigned to you** in their [notification settings](notifications.md#choose-what-you-hear-about)). Attendees also hear when the event changes or is canceled, unless they declined.

## Answer an invitation

1. Open the event.
2. Under **RSVP**, pick **Accepted**, **Tentative** or **Declined**.

Everyone starts at **Pending**, which nearly always means "haven't opened it yet" rather than "refusing to engage". On a repeating event, each date gets its own answer: accepting one Tuesday isn't accepting every Tuesday until the end of time. People following the event hear about answers.

![An event's page with the RSVP menu open on Accepted, Tentative and Declined](../images/tools/event-rsvp.webp#only-light)
![An event's page with the RSVP menu open on Accepted, Tentative and Declined](../images/tools/event-rsvp.dark.webp#only-dark)

## Let only invited people answer

Anyone who can see an event can answer it, and answering adds them to the attendees. For a guest list rather than an open door:

1. Open the event.
2. Turn off **Anyone who can see it may RSVP**.

Then only the attendees you added can answer. The dates of a repeating event all follow the series.

## Get reminded before an event

Reminders go to everyone attending an event who hasn't declined, at a lead time each person picks once for all their events. It starts at 15 minutes.

1. Open **My Settings**.
2. Select **Notifications**.
3. In the **Assigned to you** row, set **Remind me**: **At the time of the event**, 5, 10, 15 or 30 minutes, 1 hour, or 1 day before.

So the person who needs a day's warning and the person who needs five minutes can both be happy without negotiating. The switches in that same row turn reminders (and invitations) on or off for each channel. See [Notifications](notifications.md#choose-what-you-hear-about).

## Choose which calendars you see

1. Select the title at the top of the **Calendar** tab.
2. Tick the calendars to show, or **All calendars**.

The title reads **All calendars**, a count, or the one calendar's name, so you can tell at a glance when something's switched off. The choice is yours alone: hiding the soccer games doesn't hide them from the people playing soccer.

An event that is [part of another calendar](mentions-and-links.md#show-something-in-more-than-one-place) shows while either one is ticked.

The gear beside each calendar in that list opens its settings. While one calendar is all that's showing, its **Status** and **Tags** sit in a strip under the title, where you can change them.

## Switch views and filter

Pick **Day**, **Week**, **Month**, **Year** or **List** under **View**, beside **Filters**. **Today** jumps back to now.

**Filters** narrows what's shown:

- **Tasks** turns dated tasks from the initiative's projects on or off, and **Project tasks** picks which projects' tasks show.
- **Dates** limits the range.
- Status and priority filters, and filters on any [tag that holds a value](tags.md#tags-that-hold-a-value), narrow the tasks and events further.
- Presets, when the initiative's calendar layout offers any, apply a saved set of filters in one go.

[My Calendar](your-space.md#my-calendar) gathers events and dated tasks from every community you're in, on one screen. If you belong to three groups that each believe their thing is the only thing happening in your week, that's the page that settles it.

## Import events from a .ics file

Pull a whole season's games in at once from any calendar app that exports `.ics` files (most do).

1. Open the initiative's **Calendar** tab.
2. Open **More actions** (the **⋯**).
3. Select **Import .ics**.
4. Select **Choose .ics file** and pick it.
5. Pick the calendar to put the events in.
6. Check the count, then select **Import Events**.

Repeating events come in repeating, with their skipped dates and any date changed on its own. If an event can't be imported (one with no start date, say), the dialog names it.

## Forward invitations to a calendar

Give a calendar an address, and members can forward the invitations they get (the league's game schedule, the dentist, the HOA meeting nobody wants to go to) straight onto it. Each invitation becomes an event. When the organizer sends an update, forward that too and the event changes to match. Forward a cancellation and the event goes, or just the one date it cancels.

Your community needs a [mail name](running-a-community.md#pick-your-communitys-mail-name) first, and you need to be able to change the calendar.

1. Open the calendar's settings from the gear beside it under the title.
2. On **Details**, under **Email address**, type a name, such as `games`.
3. Select **Save address**.

Anyone who can add events to the calendar can then send to it, from an email address on their account. A message with no invitation in it is turned away.

## Export events to a .ics file

To push the schedule into everyone's phone calendar, including the members who will never under any circumstances open Initiative:

1. Open the **Calendar** tab.
2. Open **More actions** (the **⋯**).
3. Select **Export · iCalendar (.ics)**.

You get every date of the calendars on screen, in one file, and anyone who can see them can do this. To export one whole calendar as a `.ics` file or an **Importable file (.json)**, open its settings (the gear beside it under the title), select the **Advanced** tab, and use **Export**; that's for whoever can also delete the calendar.

An initiative with **Keep content in this initiative** switched on doesn't export at all.

## Subscribe from another calendar app

A file is a snapshot. A subscription keeps itself up to date in Google Calendar, Apple Calendar or Outlook, as a separate calendar there.

1. Open the **Calendar** tab.
2. Open **More actions** (the **⋯**).
3. Select **Subscribe**.
4. Beside the calendar you want, select **Get link**.
5. Select **Copy link** and paste it into your calendar app, or select **Open in calendar app**.

- **The link is yours.** It shows that calendar's events as you see them, and every refresh checks you still can. It arrives named after the calendar and its initiative.
- **Keep it to yourself.** Anyone holding it can read that calendar. **Get a new link** stops the old one working.
- **It's a personal [API key](../account/api-keys-and-integrations.md) underneath**, good for that one calendar's feed and nothing else. Remove it under **My Settings** › **Security**. Events the other app already copied stay there.

No **Subscribe** in the menu? Your community has switched off [API access](../security/community-security.md#api-access), or the initiative keeps its content in.

??? techspec "Repeats in files and the API"
    A repeat is an RFC 5545 rule (`RRULE`, with `EXDATE` for skipped dates and `RDATE` for extra ones), kept in UTC. In an `.ics` file, a date changed on its own is a second `VEVENT` with the series' `UID` and a `RECURRENCE-ID`. Over the API, `PATCH` and `DELETE` on a repeating event take `scope` (`this`, `following`, `all`) and the `occurrence` they start from.

## Calendars for the whole community

Some things belong to everybody rather than one initiative: holidays, the monthly potluck, game nights, the two weeks the office is closed and nobody can find out why.

Those go in the **Community calendar** plug-in, which a community admin adds from the [marketplace](plugins-and-marketplace.md). It shows up in the sidebar's **Plug-ins** section, opens on every calendar the community shares, and arrives with one calendar.

- **New Calendar** there is for community admins, and anyone given the **Community calendars** job in a [custom role](communities.md). One for holidays, one for socials, one per team, as many as you need.
- Who can add events depends on each calendar's **Access**, so a community calendar can be a schedule everybody reads and only a few can change.
- Pick which you see from the title, the same as anywhere else.

Community calendars hold the community's own events and no tasks. Removing the plug-in sends all its calendars to the trash together, where they can be recovered.

## Share a calendar, or change its color

Open the calendar's settings from the gear beside it under the title.

- **Details** holds its name, description, **Email address** (see [above](#forward-invitations-to-a-calendar)), **Color**, tags and the **Comments** switch.
- **Access** sets who can view, add events, or own it: **Viewer**, **Editor**, **Owner**, or everyone in the initiative. See [Sharing projects & files](../sharing/sharing-projects-and-files.md).
- **Properties**, on an initiative's calendar, holds the fields its events have of their own, which show on each event's page. See [Give a tool's items fields of their own](tools.md#properties).
- **Advanced** has **Export**, **Archive** and **Delete**.

Events follow their calendar's sharing.
