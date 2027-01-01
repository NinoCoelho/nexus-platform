# Google connector

Lets the assistant use each user's own Gmail, Google Calendar, Drive and Sheets. A user can connect
several Google accounts, consumer (`@gmail.com`) or Google Workspace. Tokens stay encrypted on the
gateway; every change the assistant wants to make asks the user first.

This guide is for the administrator of a Nexus server. Google facts checked in December 2026.

## 1. Before you start

- A public **https** address for the server, for example `https://nexus.example.com`. Google accepts
  plain http only for localhost.
- A domain you own, a home page and a privacy policy page.
- **One Google Cloud project per Nexus server.** Google revokes access for the whole project, so on a
  shared project a user who disconnects on one server is disconnected on the other too.

## 2. Choose who can connect

| Audience setting | Who can connect | Limits |
|---|---|---|
| **Internal** | Accounts of your own Google Workspace organization | No `@gmail.com` accounts. A Workspace admin may need to allow the app |
| **External, In production, not verified** | Any Google account | Google shows an "unverified app" warning. At most 100 new users over the whole life of the project. Meant for people you know personally |
| **External, Testing** | Up to 100 accounts you list as test users | Google ends every connection after **7 days**. Use it only for trials |
| **Personal** | Only the Google account that created the project | One account. Cannot be changed to another type later |
| **External, verified** | Anyone | Brand review, restricted-scope review and a paid security assessment (CASA) at least every 12 months, because this server stores the access |

In short: one company on Workspace, use Internal. A few known people, use External in production without
verification. The public, plan for verification.

## 3. Set up Google Cloud

1. In [console.cloud.google.com](https://console.cloud.google.com), create a project for this server.
2. **APIs & Services > Library**: enable Gmail API, Google Calendar API, Google Drive API and Google
   Sheets API. For the optional features, also Google Tasks API, People API and Google Chat API.
3. **Google Auth Platform > Branding**: app name, support e-mail, your domain, home page, privacy policy.
4. **Google Auth Platform > Audience**: apply the choice from section 2. In Testing, add every account
   that will connect, including each user's extra mailboxes.
5. **Google Auth Platform > Clients > Create client**, type **Web application**. Add the authorized
   redirect URI shown in Nexus (**Admin > Google**), for example
   `https://nexus.example.com/google/callback`. It must match exactly.
   - *Use this client for an AI-powered agent*: Nexus is one, so select it. Google says it grants no extra
     permissions. Read the note on that screen first; this guide could not confirm whether it can be undone.
   - Copy the client secret now. Google shows it only once.
6. **Google Auth Platform > Data access**: add the scopes listed in **Admin > Google**, step 4.

| | Read only | With writing allowed |
|---|---|---|
| Always | `gmail.readonly`, `calendar.readonly`, `drive.readonly` | `gmail.modify`, `calendar.readonly`, `calendar.events`, `drive` |
| Tasks | `tasks.readonly` | `tasks` |
| Contacts | `contacts.readonly`, `contacts.other.readonly`, `directory.readonly` | the same |
| Chat | `chat.spaces.readonly`, `chat.messages.readonly`, `chat.memberships.readonly` | plus `chat.messages.create` |

`openid`, `email` and `profile` are always requested. The Drive scopes also cover Sheets. Nexus never asks
for `https://mail.google.com/`, which would allow permanent deletion.

**Google Chat** works only for Workspace accounts. Sending messages also requires a Chat app configured in
the same project (**Google Chat API > Configuration**).

## 4. Set up Nexus

1. **Admin > Google**: paste the client ID and secret, choose the features, check, enable.
2. **Admin > Groups**: turn on **Google** for the groups that may use it.
3. Each user: **Settings > Google > Connect Google**, once per account. Keep every box ticked on Google's
   screen. If Google shows the "unverified app" warning: **Advanced > Go to (app name)**.

After you change features or allow writing, connected users must reconnect.

**Formatted text.** `format=markdown` works on Gmail draft/send/reply/forward, calendar event
descriptions (sent as HTML; Google Calendar shows a subset of tags) and Google Chat messages (Chat parses
the Markdown itself, `markupSyntax`). The default `text` is unchanged.

## 5. Several accounts

- The first account becomes the default. The assistant reads from it unless the user names another one.
- To send or change something with two or more accounts connected, the assistant must say which account it
  will use. The approval card shows it.
- Disconnecting removes the access at Google too, unless another user of this server still uses that same
  Google account.

## 6. Privacy

When the assistant reads an e-mail, event or file, that content goes to the AI model your organization
configured. Say so in the privacy policy you registered in Branding. Google's API Services User Data Policy
limits the use of this data to features the user sees and agreed to, and forbids selling it or using it for
advertising. Before you apply for verification, also read Google's Workspace-specific policy on AI.

## 7. Troubleshooting

| What you see | Cause and fix |
|---|---|
| `redirect_uri_mismatch` at Google | The URI registered differs from the one in Admin > Google. Changes take from 5 minutes to a few hours |
| "Google refused the client ID or the secret" | They belong to different clients, or the secret was replaced |
| "This app isn't verified" blocks a user | In Testing, the account is not on the test users list |
| Every connection stops after a week | The app is in Testing. Publish it, or use Internal |
| One account asks to reconnect | Password changed, access removed at Google, six months unused, or a Workspace policy. Other accounts are not affected |
| "Some permissions were not granted" | A box was unticked, or features changed later. Reconnect |
| "Started in another browser" | The connection must finish in the browser that started it |
| A Workspace user cannot connect | Their Workspace admin must allow the app: Admin console > Security > API controls |
| Nothing works after months without use | Google deletes OAuth clients unused for six months. Create a new one |

A Google account can hold at most 100 connections per client; the oldest stops silently after that.

## Status

Tested against a simulated Google. Not yet verified with real accounts.

## Approval

Every write shows a card naming the account.

**Skipping the card.** YOLO (chat or scheduled agents, per the group's `can_yolo_*`) and the chat's
"yes to all (30 min)" button approve without a card. A workflow run never shows one: its writes run when YOLO
for scheduled agents is on or the workflow has "Automatic execution", else the step fails at once.
