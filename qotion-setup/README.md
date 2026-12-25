# Qotion setup

A private Notion replacement on your own Mac. You, Claude and Hermes read and edit the same pages.
It installs [Qotion](https://github.com/fastestdevalive/qotion) 0.0.1 (MIT licence) unmodified.

| | |
|---|---|
| Runs on | the Mac that hosts Hermes |
| Opens on | any device signed in to your Tailscale network |
| Monthly cost | nothing |
| Data | Docker volumes on the Mac, backed up nightly |
| Sign-in | Google, invite-only after your first sign-in |

## Before you start

| Need | Check |
|---|---|
| Docker Desktop | It is open. Settings > General > "Start Docker Desktop when you sign in" is on. |
| Tailscale | It is connected on this Mac. |
| Tailscale DNS page | [MagicDNS and HTTPS Certificates](https://login.tailscale.com/admin/dns) are on. |
| Google account | The one you will sign in with. |

Turning on HTTPS publishes the Mac's Tailscale name in a public certificate log. Rename the Mac in
Tailscale first if its name says something private.

## Install

```sh
git clone https://github.com/abetopia1/tray.git ~/Downloads/tray-qotion
sh ~/Downloads/tray-qotion/qotion-setup/install.sh
```

1. The script prints a redirect address and opens the Google console.
2. Create the Google client with [docs/google-sign-in.md](docs/google-sign-in.md). It takes about 10 minutes.
3. Press Return in Terminal. Qotion starts and opens in your browser.
4. Sign in with Google. Sign-ups lock as soon as you are in.
5. If macOS asks about iCloud Drive or notifications, choose Allow.

Everything is copied to `~/qotion`, so you can delete the download afterwards.
Running the script again is safe and changes nothing that already works.

## Connect the AI apps

```sh
~/qotion/qotion connect
```

| App | Your part |
|---|---|
| Claude Code | Type `/mcp`, choose qotion, then Authenticate. |
| Claude Desktop | Quit it fully and open it again. The first use opens a sign-in page. |
| Hermes | In Qotion, open Settings > API tokens > New token. Name it Hermes, choose Read and write, and paste it when asked. |

Hermes has its own token. Revoke it on the same page to cut Hermes off and nothing else.

Then build the starter workspace, which has a home page, a notes inbox and a task database with table,
board and calendar views:

```sh
~/qotion/qotion starter
```

## Add your other devices

**iPhone**

1. Install Tailscale from the App Store and sign in to the same account.
2. Open your Qotion address in Safari and sign in.
3. Tap Share, then Add to Home Screen.
4. Open Qotion from the new icon. Settings > Notifications turns on push there. Push needs iOS 16.4 or later.

**Windows PC**

1. Install Tailscale and sign in to the same account.
2. Open your Qotion address in any browser.
3. For Claude Code there, run `claude mcp add --scope user --transport http qotion <your address>/mcp`.

`~/qotion/qotion check` prints your address.

## Check it

```sh
~/qotion/qotion check
```

It prints PASS, FAIL or TODO for Docker, Qotion, Google sign-in, Tailscale, iPhone, Claude, Hermes and
backups. Every FAIL comes with its fix.

## Backups

- Every night at 03:40, or when the Mac next wakes.
- The last 14 days stay in `~/qotion/backups`.
- A second copy goes to `Hermes Files/Qotion Backups` in iCloud Drive, or to `Qotion Backups` if that folder is missing.
- The iCloud copy leaves out the secrets. It still holds all your pages, unencrypted.
- A failed backup raises a notification on the Mac.
- `~/qotion/qotion restore` lists the backups. A restore saves the current data first.

To move to a new Mac, install there, then run `~/qotion/qotion restore "<folder in iCloud Drive>"`.

## Limits

- Qotion is unreachable while the Mac sleeps or Docker is closed.
- Claude on the web and on the phone cannot connect to Qotion. Those connect from Anthropic's servers, which cannot reach a private address. Qotion itself works on the phone.
- 0.0.1 is Qotion's first release. Read the notes before `~/qotion/qotion upgrade <version>`.
- Keep an employer's content out until that employer has agreed to it.

## Remove it

`~/qotion/qotion undo` stops Qotion and removes the Tailscale address, the nightly backup and the AI app
entries. Your pages and backups stay, and `install.sh` brings them back.

## Files

| Path | Purpose |
|---|---|
| `install.sh` | install or repair |
| `qotion` | one command for everything else |
| `bin/` | one script per action |
| `js/` | JSON and MCP helpers, run inside the Qotion image, so the Mac needs no Node |
| `release.conf` | the pinned release, image digest and checksum |
| `docs/` | [Google sign-in](docs/google-sign-in.md), [Notion import](docs/notion-import.md), [source review](docs/source-review.md) |
| `CHEATSHEET.md` | one page of daily commands |
| `tests/` | `tests/run.sh` runs every check on Linux |
