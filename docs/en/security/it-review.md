---
icon: lucide/clipboard-check
---

# Answers for an IT review

These are the questions an IT or security team asks before approving Initiative, each with a short answer and a link to the detail. The answers are for Initiative Cloud, which we run. If you run the server yourself, the software is the same and the hosting is yours: see [If you run your own server](#if-you-run-your-own-server).

If your question isn't here, email <security@beyonders.studio>.

## Documents

| Document | Where it is |
|---|---|
| Data Processing Agreement (DPA), with our security measures in Annex II and our sub-processors in Annex III | <https://initiativetasks.com/legal/dpa>. It's part of the Terms, so you don't sign it separately. |
| Privacy Policy | <https://initiativetasks.com/legal/privacy> |
| Terms of Service | <https://initiativetasks.com/legal/terms> |
| Business associate agreement (BAA) | Email <security@beyonders.studio>. See [Health information and HIPAA](initiative-cloud.md#health-information-and-hipaa). |
| Source code | [On GitHub](https://github.com/beyonders-studio/initiative), under the AGPL-3.0 license |
| Security advisories we've published | [On GitHub](https://github.com/beyonders-studio/initiative/security/advisories) |

## Hosting and your data

| Question | Answer |
|---|---|
| Where is our data kept? | In Google Cloud's Oregon region (`us-west1`), in the United States. See [How your data is kept](initiative-cloud.md#how-your-data-is-kept). |
| Which other companies handle it? | The sub-processors in Annex III of the DPA. Your community's superadmins get at least 30 days' notice before we add or replace one. |
| Is it separate from other customers' data? | Yes. Each community's content has its own schema in PostgreSQL, and the database checks every request. See [How your data is kept separate](how-your-data-is-kept-separate.md). |
| Is it encrypted on the way? | Yes, with TLS 1.2 or later. |
| Is it encrypted where it's kept? | Yes. Google Cloud encrypts the databases and backups, and each community's uploaded files have a key of their own. Initiative encrypts email addresses, dates of birth and stored secrets a second time. See [Encryption](how-your-data-is-kept-separate.md#encryption). |
| Is it backed up? | Yes. Every database is copied each night and before each release, and a copy is kept for 35 days. The job that writes the backups can't change or delete one. |
| Can we take our data out? | Yes. A community's superadmin can export the whole community. See [Getting your data out](data-and-compliance.md#getting-your-data-out). |
| What happens to it when we leave? | When you delete your community, it disappears at once. Its normal retention window is 90 days; a hold or unfinished plug-in cleanup can delay destruction. Its data leaves our backups within 50 days after destruction. |
| Is our content sent to an AI provider? | Only what somebody asks an AI feature about, when they ask. A community can use only its own AI provider. We never train AI on your content. See [AI features](../account/ai-features.md). |

## Signing in

| Question | Answer |
|---|---|
| How do people sign in? | With Google, a passkey, or a code sent to their email address. Cloud has no passwords. |
| Can we use our own single sign-on? | Yes, with OpenID Connect. You can count only the accounts in your Google Workspace domain or Microsoft Entra tenant, and require every member to sign in that way. See [Connect your sign-in provider](community-security.md#connect-your-sign-in-provider). |
| Can we require a second factor? | Yes: an authenticator code or a passkey, in every session. See [Second factor](community-security.md#second-factor). |
| How long does a session last? | It ends after 30 days without use. A community can hold its members to 12 hours, ending after 15 minutes idle. See [Session length](community-security.md#session-length). |
| What happens when somebody leaves our organization? | Remove them from your community, and their next request is refused. If your provider's groups decide who's a member, taking them out of the group does the same at their next sign-in, or within about 15 minutes where the provider issues refresh tokens. See [Where your people land](community-security.md#where-your-people-land). |
| Can we control API keys? | Yes. You can turn off any member's keys for your community. See [API access](community-security.md#api-access). |

Your own single sign-on, a required second factor, 12-hour sessions and turning off API keys may not be available on some plans.

## Who can see your content

| Question | Answer |
|---|---|
| Who in our organization can see what? | Members see the initiatives they're in and what's shared with them. Community admins see everything in the community except its members' direct messages. See [Sharing & access](../sharing/index.md). |
| Can Initiative's staff see our content? | In Initiative, only through an access grant, which covers one community, gives a reason and ends within 24 hours. A second person approves it. In an emergency, a senior person can give themselves one for up to 4 hours. See [Four gates and two overrides](how-your-data-is-kept-separate.md#four-gates-and-two-overrides). |
| Who can reach the servers underneath? | Only the people who maintain them, with two-step verification. Their administrative actions are recorded in Google Cloud's audit logs for 400 days. |
| Will we know when staff open our community? | When it's for a support case, we email your superadmins as it starts. For a security or moderation case, we may tell them later or not at all. You can ask us for the records of access to your community. |
| Can staff read direct messages? | No. They're end-to-end encrypted, and the keys stay on the devices in the conversation. See [Private messages](private-messages.md). |
| What's recorded, and for how long? | Sign-ins, staff access and every request made under it, and changes to roles, sharing, settings and accounts. Entries are kept for 400 days in storage that's locked against changing or deleting them sooner. See [Accountability](data-and-compliance.md#accountability). |

## How Initiative is tested

| Question | Answer |
|---|---|
| Does somebody outside test it? | Yes. An outside security firm runs a penetration test every year. |
| How do you look for known vulnerabilities? | Every pull request is scanned, the released code is scanned every week, and the images Cloud runs are scanned every night. |
| How is a release checked? | It has to pass automated tests, which include tests of the separation between communities. A new version then runs on our demo server for three days before Cloud takes it. A fix to a version Cloud already runs goes out as soon as it passes. |
| How do we report a vulnerability? | Email <security@beyonders.studio>. We acknowledge a report within 48 hours. See [Reporting a problem](reporting-a-problem.md#a-vulnerability-in-initiative). |

## Compliance

| Question | Answer |
|---|---|
| Do you have SOC 2 or ISO 27001? | Google Cloud, which hosts Initiative Cloud, has [both](https://cloud.google.com/security/compliance/offerings). Initiative Cloud doesn't have a SOC 2 report or an ISO 27001 certificate of its own. |
| Can we keep health information in it (HIPAA)? | Yes, under a BAA with us. See [Health information and HIPAA](initiative-cloud.md#health-information-and-hipaa). |
| Does the DPA cover the GDPR and the CCPA? | Yes. It includes the EU's Standard Contractual Clauses and the UK addendum. |
| When would you tell us about a data breach? | Without undue delay, and within 72 hours of finding out where that's feasible. The DPA says what the notice contains. |

## If you run your own server

You host your community's data, so the DPA, the BAA and our backups don't apply. Optional features can still send data to us, including push notifications through our relay and feedback people choose to send. See [What leaves the server](data-and-compliance.md#what-leaves-the-server). The separation between communities, the sign-in controls, the sharing rules and the audit entries are part of the software, so you have those.

These are yours to decide and to answer for:

| What | Where to start |
|---|---|
| Where the server is, and HTTPS in front of it | [Installation](../running-a-server/installation.md) |
| Backups and updates | [Backups & updates](../running-a-server/backups-and-updates.md) |
| Encrypting the database's disk and the stored files | [Encrypting stored files](../running-a-server/object-storage.md#encrypting-stored-files) |
| How people sign in, and how long sessions last | [Single sign-on](../running-a-server/single-sign-on.md) and [Configuration](../running-a-server/configuration.md) |
| Who helps run the server, and what they can reach | [Platform roles](../running-a-server/platform-roles.md) |
| How long the audit entries and deleted data are kept | [Data & compliance](data-and-compliance.md#a-checklist-for-whoever-runs-the-server) |

Every image we publish is signed and carries a list of what's inside it (an SBOM). See [Checking an image is ours](../running-a-server/installation.md#checking-an-image-is-ours).
