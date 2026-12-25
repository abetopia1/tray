// Talks to Qotion's MCP endpoint from inside the app container. The API token comes on stdin.
//   check     prints the workspaces the token can use
//   starter   builds the starter workspace once
import { readFileSync } from "node:fs";

const mode = process.argv.at(-1);
const token = readFileSync(0, "utf8").trim();
const endpoint = `http://127.0.0.1:${process.env.PORT ?? "3000"}/mcp`;
let nextId = 1;

async function call(name, args = {}) {
  const res = await fetch(endpoint, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({ jsonrpc: "2.0", id: nextId++, method: "tools/call", params: { name, arguments: args } }),
  });
  const body = await res.json();
  if (!res.ok || body.error) throw new Error(body.error?.message ?? `HTTP ${res.status}`);
  const text = (body.result.content ?? []).map((part) => part.text ?? "").join("");
  if (body.result.isError) throw new Error(text);
  return body.result.structuredContent ?? JSON.parse(text);
}

async function check() {
  const { workspaces } = await call("list_workspaces");
  console.log(workspaces.map((w) => w.name).join(", "));
}

const HOME = "Home base";

const HOME_TEXT = `Everything starts here. Add to it from any device, or ask Claude or Hermes to.

## Today

- [ ] Pick the one task that matters most
- [ ] Clear the Notes inbox

## How this works

- **Notes inbox** holds quick notes. Put anything there and sort it later.
- **Tasks** holds what you mean to do. Fill in **Next step** before you stop, so it is easy to pick up again.
- Keep **Doing** to three tasks or fewer. Use **Waiting** when it is someone else's turn.

## Things to ask Claude or Hermes

- "Add a task to Qotion: renew the car registration, due next Friday."
- "What is in Doing, and what is the next step for each?"
- "Read my Notes inbox and turn anything actionable into tasks."
`;

const INBOX_TEXT = `Quick notes land here. Add a line, or add a page under this one.

- [ ] Example: delete this line and write your first note
`;

const TASK_PROPERTIES = [
  {
    name: "Status",
    type: "status",
    default_option: "Next",
    options: [
      { name: "Next", color: "blue", group: "to_do" },
      { name: "Someday", color: "gray", group: "to_do" },
      { name: "Doing", color: "yellow", group: "in_progress" },
      { name: "Waiting", color: "orange", group: "in_progress" },
      { name: "Done", color: "green", group: "complete" },
    ],
  },
  { name: "Due", type: "date" },
  { name: "Next step", type: "text" },
  {
    name: "Priority",
    type: "select",
    options: [
      { name: "High", color: "red" },
      { name: "Normal", color: "blue" },
      { name: "Low", color: "gray" },
    ],
  },
  {
    name: "Area",
    type: "select",
    options: [
      { name: "Home", color: "green" },
      { name: "Family", color: "pink" },
      { name: "Learning", color: "purple" },
      { name: "Projects", color: "orange" },
      { name: "Travel", color: "brown" },
    ],
  },
];

async function allPages(args) {
  const pages = [];
  let cursor;
  do {
    const page = await call("list_pages", { ...args, limit: 100, ...(cursor && { cursor }) });
    pages.push(...page.pages);
    cursor = page.next_cursor;
  } while (cursor);
  return pages;
}

// Finds the page or creates it, so an interrupted run picks up where it stopped.
async function ensurePage(siblings, parent, page) {
  const found = siblings.find((p) => p.type === "page" && p.title === page.title);
  if (found) return { ...found, existed: true };
  const { pages } = await call("create_pages", { parent, pages: [page] });
  return { ...pages[0], existed: false };
}

async function starter() {
  const { workspaces } = await call("list_workspaces");
  const team = workspaces.flatMap((w) => w.teams).find((t) => t.kind === "personal");
  if (!team) throw new Error("this token cannot see your Private section");

  const home = await ensurePage(await allPages({ team_id: team.id }), { private: true }, {
    title: HOME, icon: "🏠", content: HOME_TEXT,
  });
  const children = await allPages({ parent_page_id: home.id });
  const inbox = await ensurePage(children, { page_id: home.id }, { title: "Notes inbox", icon: "📥", content: INBOX_TEXT });

  const tasks = children.find((p) => p.type === "database" && p.title === "Tasks");
  if (home.existed && inbox.existed && tasks) {
    console.log(`The starter workspace is already there: ${home.url}`);
    return;
  }
  if (!tasks) {
    const db = await call("create_database", {
      parent: { page_id: home.id }, title: "Tasks", icon: "✅", inline: true, properties: TASK_PROPERTIES,
    });
    await call("create_view", { database_id: db.id, name: "Board", type: "board", group_by: { property: "Status", sort: "manual" } });
    await call("create_view", { database_id: db.id, name: "Calendar", type: "calendar", date_property: "Due" });
  }
  console.log(`Built the starter workspace: ${home.url}`);
}

try {
  await { check, starter }[mode]();
} catch (err) {
  console.error(err.message);
  process.exitCode = 1;
}
