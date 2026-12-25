# Source review

Reviewed on 2026-12-24: Qotion v0.0.1 (commit `f15f510`), about 136,000 lines of TypeScript without tests.
The method was searching for every outgoing call, reading the code around each one, and watching the
running app's traffic.

## Verdict

- Qotion does not send your pages, usage or errors to its author or to an analytics service.
- It has no telemetry. Its sign-in library, Better Auth, has an optional one that is off, and Qotion never turns it on.
- Nothing found hides a call or runs downloaded code.

## Outside services

| Service | When | What it gets |
|---|---|---|
| Google (`accounts.google.com`, token endpoint) | you sign in | a sign-in request with your name, email and profile picture scope |
| Apple, Google, Mozilla or Microsoft push | you turn on push on a device | encrypted notification text, sent only to their four known hosts |
| Any site you name | an AI app adds a picture or file by address | a download request from your Mac. Private and Tailscale addresses are refused. |
| Any site with a picture on your page | your browser opens the page | a picture request from your browser |
| Notion API | you run the import command | read requests with your token |
| Email server, S3 storage | only if you add them to `.env` | off in this setup |

The setup itself also contacts these:

| Service | When |
|---|---|
| GitHub | `install.sh` and `upgrade` download the release |
| GitHub and Docker Hub image registries | the first start and upgrades |
| Google | `check` tests the sign-in address |
| Tailscale | carries traffic between your devices, encrypted end to end |
| iCloud Drive | holds the second backup copy, unencrypted by this setup |
| npm | Claude Desktop downloads `mcp-remote` on first use |

Claude and Hermes send whatever they read from Qotion to their own model provider. That is how those apps work.

## Traffic seen

The release app's DNS lookups and outgoing connections were recorded while it started, built the starter
workspace, served the web page, began a Google sign-in, searched and sat idle.

| Moment | Contacted |
|---|---|
| All of the above | its own database, nothing else |
| A page with `https://www.example.com/a.png` was made through MCP | `www.example.com` |

A finished Google sign-in was not recorded, because that needs a real client.

## Risks to know

| Risk | What this setup does |
|---|---|
| Sign-ups are open by default | locks them after your first sign-in |
| It is a first release, with one version published | pins it, backs up nightly and before every upgrade |
| Database changes only go forward | `restore` brings back the matching release with the data |
| A read-and-write token can change or trash any page in its workspace | gives Hermes its own token, which you can revoke alone |
| Text on a page can try to instruct an AI that reads it | Qotion tells the AI to treat page text as data. Be careful with pages copied from strangers. |
| `mcp-remote` for Claude Desktop is a third-party package | uses the exact version Qotion's own guide pins, 0.17.4 |

## Pinned release

| | |
|---|---|
| Image | `ghcr.io/fastestdevalive/qotion:0.0.1` at the digest in `release.conf` |
| Compose file | checked against the SHA-256 in `release.conf`, and identical to the one in the source tag |
| Container | read-only, no extra privileges, listens on this Mac only |

The published image was compared, file by file, with one built from the same source tag. All 27,000 files
match except a build date, an 8-character build label, and the web file names that follow from that label.
One package manager state file was not readable, so it was not compared.
