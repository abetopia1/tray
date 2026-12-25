// Test only. Signs in on Qotion's development server, because the release only accepts Google.
//   node session.mjs <email>            prints a workspace id and two new API tokens as JSON
//   node session.mjs <email> --sign-in  prints only whether sign-in was allowed
const base = "http://localhost:4319"; // must equal APP_URL, or the test route answers 404
const [email, only] = process.argv.slice(process.argv.indexOf("-") + 1);
let cookie = "";
let user = {};

async function api(method, path, body) {
  const headers = { origin: base, cookie, "content-type": "application/json", ...user };
  const res = await fetch(base + path, { method, headers, body: body && JSON.stringify(body) });
  const set = res.headers.getSetCookie().map((c) => c.split(";")[0]);
  if (set.length > 0) cookie = set.join("; ");
  const text = await res.text();
  if (!res.ok) throw new Error(`${res.status} ${JSON.parse(text).error?.code ?? text}`);
  return text === "" ? null : JSON.parse(text);
}

try {
  const me = await api("POST", "/api/test/sign-in", { email, name: "Test Person" });
  if (only === "--sign-in") {
    console.log("allowed");
  } else {
    user = { "x-tn-account": String(me.accountIndex), "x-tn-user": me.userId };
    const { workspaces } = await api("GET", "/api/v1/workspaces");
    const workspace = workspaces.find((w) => w.kind === "personal").id;
    const token = async (name, scope) =>
      (await api("POST", `/api/v1/workspaces/${workspace}/api-tokens`, { name, scope })).token;
    console.log(JSON.stringify({ workspace, write: await token("Hermes", "read_write"), read: await token("Reader", "read") }));
  }
} catch (err) {
  console.log(`refused: ${err.message}`);
  process.exitCode = 1;
}
