---
icon: lucide/cloud
---

# Initiative Cloud

Initiative Cloud is the version of Initiative that the team who makes it runs for you. The rest of this section describes the software, which is the same on every server. This page covers what we do as the people running Cloud: how it keeps and backs up your data, how it holds health information, and where its monitoring lives.

## How your data is kept

| What | How |
|---|---|
| Uploaded files | Each community's files are encrypted with a key of its own, and those keys are protected by a key held in Google Cloud Key Management Service. See [Encryption](how-your-data-is-kept-separate.md#encryption). |
| Backups | A copy of every database each night, kept for 35 days |

## Health information and HIPAA

Initiative Cloud can hold protected health information (PHI). We sign a business associate agreement (BAA) with a clinic, practice or other covered entity that keeps PHI in Initiative. Email <security@beyonders.studio> to arrange one.

The hosting underneath is covered the same way. Cloud runs on Google Cloud, under [Google Cloud's HIPAA business associate agreement](https://cloud.google.com/terms/hipaa-baa), which covers the Google Cloud services that store, process and carry your data.

### Set up a community to hold health information

Set your community up this way before any PHI goes in. The BAA requires the second and third steps for as long as the community holds PHI.

1. **Keep PHI in its own initiative.** Give it a name and description that say it holds PHI, such as "Client charts (PHI)", and add only the people who need it. Other members can't open anything in it unless an item is shared with them. Community admins can open everything in every initiative, so make only people who may see PHI admins. See [Sharing & access](../sharing/index.md).
2. **Hide notification details for it.** In **Community settings › Security**, under **Privacy**, set **Hide notification details** to **Everything**, or to **Only what I choose** with each initiative that holds PHI ticked. A notification that leaves the app then says only what kind of thing happened, such as "You were mentioned in a comment". See [What notifications carry](community-security.md#what-notifications-carry).
3. **Turn off the platform's AI.** In **Community settings › Integrations**, turn off **Use the platform's AI**. See [Use only your community's own AI](../account/ai-features.md#use-only-your-communitys-own-ai).

Only the community's superadmin sees the **Security** tab, and only once the community has its own security standard, which may not be available on some Cloud plans. See [Who can change these settings](community-security.md#who-can-change-these-settings).

An AI connection your community sets up itself, and a plug-in you add to an initiative that holds PHI, send data to their own vendors. Those arrangements are between your community and that vendor.

## Monitoring stays inside

Cloud's monitoring runs on infrastructure we operate, alongside your data. Logs, metrics and alerts are collected, stored and read there, by software we run ourselves. No outside monitoring, logging or error-tracking service receives your data.

| What | Kept for |
|---|---|
| Application logs | 30 days |
| The [audit log](data-and-compliance.md#accountability) | 400 days |
| Metrics | 15 days |

## Who can reach your data

Our staff reach a community only through a grant that expires and is recorded, as on any server running Initiative. Access for a support case is emailed to the community's superadmins when it starts. See [How your data is kept separate](how-your-data-is-kept-separate.md) and [Accountability](data-and-compliance.md#accountability).
