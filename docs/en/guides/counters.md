---
icon: lucide/hash
---

# Counters

A **counter** tracks a number that moves: tickets sold, seats left, money raised, points scored, laps run, cups of coffee the PTA board has had since September.

A number typed into a document is one person's number, and by Thursday it's wrong. A counter is everybody's. Tap it on your phone and the screen at the front of the room changes with it.

Counters live in **counter groups**, because they almost always come in sets: one per table at the fundraiser, one per team, one per donation jar. A group is the [tool](tools.md); the counters are what's inside it.

## Add Counters to your community

Counters is a free [plug-in](plugins-and-marketplace.md) from the marketplace. Your community's [superadmin](running-a-community.md#why-superadmin-is-separate) adds it from the community's marketplace and picks the initiatives it goes in. After that it works like any other tool there: each initiative [switches it on or off](tools.md#turn-a-tool-on-or-off-for-an-initiative), and each role says who can see counter groups and who can make them. See [Use a tool a plug-in added](plugins-and-marketplace.md#use-a-tool-a-plug-in-added).

## Make a counter group

You need a role in the initiative that can create counter groups. If there's no **Create Counter Group** button, ask one of the initiative's managers.

1. Open the initiative and select its **Counters** tab.
2. Select **Create Counter Group**. (On a phone, it's the **+** at the bottom of the screen.)
3. Type a name, and a **Description** if you like.
4. Select **Create Counter Group**.

The group is ready for its first counter. On the **Counters** tab, each group's card shows its first four counters, so you can check the score without opening anything.

## Add a counter

You need edit access to the group.

1. Open the group.
2. Select **Add Counter**.
3. Type a name, and pick a **Color** or keep the one it suggests.
4. Set a **Min** and **Max** if the number has bounds. Seats can't go below zero, and the gym only holds 300.
5. Set the **Step**: how much one tap moves it. Set it to 5 and each tap is five.
6. Set the **Initial value**, where the counter starts and where a reset sends it back to.
7. Pick a **View mode**: **Number**, **Progress bar** or **Segmented clock**.
8. Select **Add Counter**.

The new counter starts at its initial value. Counters take decimals, so a fundraising total in dollars and cents works as well as a headcount. The step has to be more than zero, and the min can't be more than the max.

### Pick a view mode

- **Number**, when the value is the message: a total, a tally, a score.
- **Progress bar**, when the value only means something against a target. $2,400 raised is a fact; $2,400 of $3,000 is a story.
- **Segmented clock**, when you're counting down a handful of things: rounds, doses, lives, attempts.

A progress bar and a segmented clock both need a **Min** and a **Max**. Without both, the counter shows as a number.

![A counter group with progress bars, a number and a segmented clock](../images/counters/counter-group.webp#only-light)
![A counter group with progress bars, a number and a segmented clock](../images/counters/counter-group.dark.webp#only-dark)

## Change the count

Tap **+** or **−** beside a counter. Each tap moves it by its step, and the buttons gray out at the min and max.

To set an exact number, tap the number itself and type. It saves when you press ++enter++, tap away, or stop typing for a moment.

The count never goes past the counter's min or max, however it's changed. Anyone who can only view the group watches the count change with the buttons grayed out; changing it takes edit access.

## Show a counter full screen

Counters usually get read from the back of a school gym by somebody who left their glasses in the car. Full screen is for them.

1. Open the counter's **More actions** menu (the **⋮** on its card).
2. Select **Open full screen**.

The counter fills the screen in its own color, with big **+** and **−** buttons. When the group has more than one counter, **Previous counter** and **Next counter** move between them (so does swiping sideways), and the position ("2 / 5") shows which one you're on. **Exit full screen**, the **X** at the top, takes you back. Anyone who can see the group can open it, which makes it handy on a projector or a tablet propped up by the door.

## Edit or remove a counter

1. Open the counter's **More actions** menu.
2. Select **Edit Counter**.
3. Change what you need. Each field saves as you change it.

To remove one, select **Remove Counter** in the same menu, then confirm. It goes to the trash, and you can restore it from [My Settings › Trash](../account/profile-and-preferences.md#trash) until the community's retention period runs out. Changing a min or max pulls the count back inside the new bounds if it was outside them.

How the edit dialog is laid out is the group's **Counter page** [layout](layouts.md), under **Settings** › **Layouts**. A link to a counter, from a task or a search, opens the same layout as a page of its own.

## Reset counters

- **One counter:** open its **More actions** menu and select **Reset**. It goes back to its initial value, or to the nearer bound if the initial value is outside them.
- **The whole group:** select **Reset All** in the strip at the top of the group, then confirm. It's the button for between sessions.

## Duplicate a counter

1. Open the counter's **More actions** menu.
2. Select **Duplicate**.

The copy lands in the group with "(Copy)" after its name, keeping the count, the bounds, the step, the color and the view mode. It's for when the second team turns up.

## Arrange the group

- **Reorder** counters by dragging each by its handle (**Drag to reorder**). The order you drag is everyone's.
- **Sort** them by **Name (A→Z)**, **Name (Z→A)**, **Count (low→high)** or **Count (high→low)**. A sort changes only your screen, and the dragged order stays as it was for everyone else.
- **Show as Grid** or **Show as Rows**, the button at the start of the strip, switches between rows and a grid of square cards. That choice is yours alone too.

**Add Counter**, **Sort** and **Reset All** are only there for people with edit access.

## Settings, sharing and the rest

A counter group's **Settings** has **Details**, **Access**, **Layouts** and **Advanced**, and the group shares, tags, archives, exports, duplicates and goes to the trash like every other tool. See [Tools](tools.md). **Version history**, in the **⋯** beside the group's name, lists every change to it. A group can be tagged; the counters inside it can't.

Groups and counters both have **Connections**, for linking them to tasks, files and anything else in the initiative. See [Mentions & links](mentions-and-links.md#connections). A task that's **blocked by** a counter waits until the count reaches its max, which is what "we can't book the bus until 40 kids have signed up" looks like written down. See [See what's blocking a task](mentions-and-links.md#see-whats-blocking-a-task).

A [dashboard](dashboards.md) can show counters too, beside everything else.
