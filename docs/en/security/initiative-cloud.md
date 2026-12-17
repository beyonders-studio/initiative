---
icon: lucide/cloud
---

# Initiative Cloud

Initiative Cloud is the server we run for you. The rest of this section covers the software, which is the same on every server.

## How your data is kept

| What | How |
|---|---|
| Where it runs | Google Cloud's Oregon region (`us-west1`), in the United States. Google receives your connection at the nearest of its locations, which may be in another country, and passes it on to Oregon encrypted. Enterprise customers can ask for a deployment of their own in another region. |
| Connections | TLS 1.2 or later |
| Databases | Encrypted at rest by Google Cloud. Initiative also encrypts [sensitive fields](how-your-data-is-kept-separate.md#encryption) itself. |
| Uploaded files | Each community's files are encrypted with a key of its own, and those keys are protected by a key held in Google Cloud Key Management Service. See [Encryption](how-your-data-is-kept-separate.md#encryption). |
| Backups | A copy of every database each night and before each release, kept for 35 days. The job that writes the copies can't change or delete one. |

## Health information and HIPAA

We sign a business associate agreement (BAA) with a clinic, practice or other covered entity that keeps protected health information (PHI) in Initiative. Email <security@beyonders.studio> to arrange one. The hosting underneath is covered by [Google Cloud's own BAA](https://cloud.google.com/terms/hipaa-baa).

### Set up a community to hold health information

Set your community up this way before any PHI goes in. The BAA requires the second and third steps for as long as the community holds PHI.

1. **Keep PHI in its own initiative.** Give it a name and description that say it holds PHI, such as "Client charts (PHI)", and add only the people who need it. Other members can't open anything in it unless an item is shared with them. Community admins can open everything in every initiative, so make only people who may see PHI admins. See [Sharing & access](../sharing/index.md).
2. **Hide notification details for it.** In **Community settings › Security**, under **Privacy**, set **Hide notification details** to **Everything**, or to **Only what I choose** with each initiative that holds PHI ticked. A notification that leaves the app then says only what kind of thing happened, such as "You were mentioned in a comment". See [What notifications carry](community-security.md#what-notifications-carry).
3. **Turn off the platform's AI.** In **Community settings › Integrations**, turn off **Use the platform's AI**. See [Use only your community's own AI](../account/ai-features.md#use-only-your-communitys-own-ai).

Only the community's superadmin sees the **Security** tab, and only once the community has its own security standard, which may not be available on some Cloud plans. See [Who can change these settings](community-security.md#who-can-change-these-settings).

An AI connection your community sets up itself, and a plug-in you add to an initiative that holds PHI, send data to their own vendors. Those arrangements are between your community and that vendor.

## Monitoring stays inside

We run Cloud's monitoring ourselves, alongside your data. No outside monitoring, logging or error-tracking service receives it.

| What | Kept for |
|---|---|
| Application logs | 30 days |
| The [audit log](data-and-compliance.md#accountability) | 400 days |
| Metrics | 15 days |

## Who can reach your data

Our staff reach your community only through an access grant. It covers one community, gives a reason and ends within 24 hours, and a second person approves it. In an emergency, a senior person can give themselves one for up to 4 hours. Every request made under a grant is [recorded](data-and-compliance.md#accountability).

## Documents for an IT review

- [Data Processing Agreement](https://initiativetasks.com/legal/dpa), with our security measures and sub-processors. It's part of the Terms, so there's nothing to sign.
- [Privacy Policy](https://initiativetasks.com/legal/privacy) and [Terms of Service](https://initiativetasks.com/legal/terms).
- For a BAA, or a question these pages don't answer, email <security@beyonders.studio>.

An outside firm tests Initiative's security every year. Google Cloud holds SOC 2 and ISO 27001 for the hosting. Initiative Cloud doesn't hold a certification of its own.
