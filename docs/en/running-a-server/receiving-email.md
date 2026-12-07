---
icon: lucide/inbox
---

# Receiving email

Initiative can take mail as well as send it. A community gets a mail name, and its projects, calendars and plug-ins get addresses under it, like `orders@acme.in.example.com`. A member forwards the supplier's email about a late order to that address, and it turns up as a task, attachments and all, rather than sitting in one person's inbox until they go on vacation.

It's off until you set a domain for it. Sending mail is a separate setup, on [Email](email.md).

## How mail gets in

The app listens for SMTP itself, in the same process that serves the API. Nothing else needs installing, and no mailbox is ever polled.

```
sender's mail server ──port 25──▶ your host ──▶ the app's listener (INBOUND_SMTP_PORT)
```

Every address on the server ends in the one domain you choose, so one wildcard MX record covers every community's mail name.

## Settings

All four are environment variables. Each takes effect on restart.

| Variable | What it takes | Default |
|---|---|---|
| `INBOUND_EMAIL_DOMAIN` | The domain every address ends in, such as `in.example.com`. Empty turns receiving off: no listener, and communities see no email settings. | Empty |
| `INBOUND_SMTP_PORT` | The port the listener opens inside the container. Map port 25 on your host to it. | `2525` |
| `INBOUND_SMTP_TLS_CERT` | Path to a PEM certificate for the listener's STARTTLS. | Empty |
| `INBOUND_SMTP_TLS_KEY` | Path to its PEM private key. | Empty |

With both TLS paths set, the listener offers STARTTLS, and sending servers encrypt the connection. With either missing, it offers none, and mail arrives unencrypted. Most sending servers deliver either way. The certificate should name the host your MX record points at.

## Set it up

1. Pick a domain for addresses, such as `in.example.com`. A subdomain keeps it apart from the mail your people already get at `example.com`.
2. Point a host name at your server, such as `mx.example.com` with an `A` record.
3. Add a wildcard MX record, `*.in.example.com`, pointing at that host. Every mail name is a subdomain of your domain, so this one record covers them all.
4. Open port 25 to your host, and forward it to the app's `INBOUND_SMTP_PORT`. In `docker-compose.yml`, that's a second line under the app's `ports`:

    ```yaml
    ports:
      - "8173:8173"
      - "25:2525"
    ```

5. Set `INBOUND_EMAIL_DOMAIN`, and the two TLS paths if you have a certificate, then restart.
6. Under **Operator dashboard → Communities**, select **Manage** on a community and turn on its **Email** switch. See [What you decide per community](platform-roles.md#what-you-decide-per-community).

Its admins then pick a mail name under **Community Settings → Community → Email**, and the addresses follow (see [Pick your community's mail name](../guides/running-a-community.md#pick-your-communitys-mail-name)).

Forward port 25 so the listener sees the sending server's own IP address. A proxy that replaces it leaves only the DKIM half of the sender check (below) able to pass.

## Who may send

Mail is taken only from a member of the community the address belongs to. For each message, the listener checks:

| Check | Refused when |
|---|---|
| The **From** header | It doesn't name exactly one address. |
| DMARC for that address's domain | It doesn't pass. The listener reads the domain's DKIM, SPF and DMARC records itself, so the server needs to reach DNS. |
| The address | No active account has it as a confirmed address. |
| Membership | The account isn't a member of the community, or is only a guest in it. |
| The community's sign-in rules | The community has set its own sign-in requirements under **Security**. Email can't meet them, so that community takes no mail. |
| What the address does | The member couldn't do it in the app: add a task to that project, or add events to that calendar. |

The addresses themselves aren't secret, and don't need to be. Who may send is the control.

## What mail becomes

| Address belongs to | What a message becomes |
|---|---|
| A project | A task. Its title is the subject (or the first line, or the sender's address), and its description is the message's text, or its HTML turned into text. Attachments are stored with the task and linked at the end of its description, and inline images show in place. A reply to that email, matched by its `In-Reply-To` and `References` headers, becomes a comment on the task instead. |
| A calendar | Events, from the invitations (`text/calendar` parts or `.ics` attachments) it carries. A later invitation with the same UID changes the event, or the one date of it that the invitation names, and a cancellation removes the event or the one date it names. A message with no invitation is refused. |
| A plug-in | The whole message, as received, for the plug-in's `email` hook, naming the member who sent it. It waits up to 7 days for the plug-in to take it, including while the plug-in is turned off or can't be reached, tried again with a growing wait capped at an hour. |

The task, comment or event is made as the member who sent it, and carries their name. Attachments count against the community's [storage limit](object-storage.md#per-community-storage-limits).

The same email arriving twice (a sending server retrying, say) makes one task, one event and one plug-in delivery. A reply that arrives twice makes two comments.

## Limits and replies

| Limit | Value |
|---|---|
| Largest message | 25 MiB |
| Recipients in one message | 20 |
| Messages from members to one address | 100 an hour, while `RATE_LIMIT_ENABLED` is on |

An address name and a mail name are lowercase letters, digits and hyphens, 63 characters at most, and can't start or end with a hyphen. Addresses with a `+tag` aren't recognized.

Every refusal is an SMTP reply, given while the sending server is still connected. The listener never sends a bounce of its own afterwards.

| Reply | When |
|---|---|
| `550 5.1.1 No such address` | No community has that mail name, the address doesn't exist, the community isn't active or its **Email** switch is off, or the community has moved to another mail name. |
| `550 5.7.1 The sender's address could not be verified` | The From header or DMARC check failed. |
| `550 5.7.1 The sender may not send to this address` | The sender isn't a member who may do what the address does. |
| `550 5.6.0 This address takes calendar invites only` | A calendar's address got a message with no invitation it could read. |
| `552 5.2.2 The community's storage is full` | Its attachments would go over the community's storage limit. |
| `451 4.7.1 Too much mail for this address, try again later` | Members have sent the address 100 messages this hour. |
| `452 4.5.3 Too many recipients` | The message names more than 20 of your addresses. |
| `451 4.3.0 Could not take the message now, try again later` | Something failed while saving. The sending server tries again later, and the failure is logged at WARNING. |

A message to several addresses is taken if any of them takes it. If one of them answers with a `451`, the whole message is told to try again later, and the addresses that already took it recognize it when it comes back.

## Mail names

A community's mail name is its own for good. Once a community has used a name, no other community can take it, even after it moves to another one. The name it moved off takes no more mail.
