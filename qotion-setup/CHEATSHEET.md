# Qotion cheat sheet

Your address: `~/qotion/qotion open`

## Commands

| Do this | Run this |
|---|---|
| Open Qotion | `~/qotion/qotion open` |
| Test everything | `~/qotion/qotion check` |
| Back up now | `~/qotion/qotion backup` |
| List backups | `~/qotion/qotion restore` |
| Go back to the newest backup | `~/qotion/qotion restore latest` |
| Start or stop | `~/qotion/qotion start` / `stop` |
| Read the log | `~/qotion/qotion logs` |
| Move to a new release | `~/qotion/qotion upgrade <version>` |
| Reconnect Hermes | `~/qotion/qotion connect hermes` |
| Remove the setup, keep the data | `~/qotion/qotion undo` |

## Ask Claude or Hermes

- "Add a task to Qotion: renew the car registration, due next Friday."
- "What is in Doing, and what is the next step for each?"
- "Read my Notes inbox and turn anything actionable into tasks."
- "Make a Qotion page from these notes, under Home base."

## When something is wrong

| You see | Do this |
|---|---|
| The page does not load on any device | Wake the Mac and open Docker, then `~/qotion/qotion start` |
| It loads on the Mac only | Turn on Tailscale on the other device |
| `redirect_uri_mismatch` | Add the exact address that `check` prints to the Google client |
| `access_denied` | Add your account under Audience > Test users in the Google console |
| Claude cannot connect | `/mcp` in Claude Code, choose qotion, Authenticate |
| "backup failed" notification | `~/qotion/qotion check`, then the fix it prints |

## Invite someone

1. Invite them to your Tailscale network.
2. Add their Google account as a test user in the Google console.
3. Invite them inside Qotion. Sign-ups stay locked for everyone else.
