# Bring pages over from Notion

Your Notion pages are only read. Nothing there changes.

| Way | Good for | Needs |
|---|---|---|
| A. Ask Claude | pages, templates, small databases | Claude Code or Claude Desktop connected to both apps |
| B. Import command | one large database, exact copy | a Notion integration token |

Make a backup first with `~/qotion/qotion backup`.

## A. Ask Claude

1. Connect Qotion with `~/qotion/qotion connect`.
2. Connect Notion to the same app. In Claude Code, run `claude mcp add --scope user --transport http notion https://mcp.notion.com/mcp`, then type `/mcp` and sign in.
3. In Qotion, open Templates > **Import from Notion**.
4. Paste the link of your Notion page and choose where it should go.
5. Copy the message Qotion writes for you into a new Claude chat.
6. Compare a few pages with the originals.

Everything lands under one new page. To undo the import, delete that page.
A large page uses a good part of your Claude plan, so start with a small one.

## B. Import command

1. In Notion, open Settings > Connections > Develop or manage integrations > New integration. Grant **Read content** only.
2. Share the database and its parent page with the integration.
3. Copy the 32-character id from the database's link.
4. Find your workspace name in the Qotion address, between `/w/` and the next slash.
5. Do a dry run. It prints a report and writes nothing:

```sh
cd ~/qotion
printf 'Notion token (hidden): '; read -rs NOTION_TOKEN; echo; export NOTION_TOKEN
docker compose exec -e NOTION_TOKEN app node dist/import-notion.js \
  --source api --database <database id> --workspace <workspace> --team General --dry-run
```

6. Run the last command again without `--dry-run`.
7. Run `unset NOTION_TOKEN`, then delete the integration in Notion.

The token stays out of every file this way.

## What does not come over

| Item | Result |
|---|---|
| Gallery and timeline views | skipped and listed in the report |
| People columns | left out, the rows still come |
| Filters on a specific person | dropped and listed |
| Created by, edited by | show you |

Running the import again updates the same rows. It never brings back what you put in Qotion's trash.
