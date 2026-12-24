// Small readers for the Google sign-in step. Input comes on stdin.
//   <redirect address>   checks a client JSON file: ok, missing-uri, wrong-type or unreadable
//   --url                prints the sign-in address from Qotion's answer
//   --error              prints Google's error code from the address of its error page
// None of them prints a client's secret.
import { readFileSync } from "node:fs";

const [mode] = process.argv.slice(2);
const input = readFileSync(0, "utf8");

function json(text) {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

function clientFile() {
  const file = json(input);
  if (file === null) return "unreadable";
  if (!file.web?.client_id || !file.web.client_secret) return "wrong-type";
  return (file.web.redirect_uris ?? []).includes(mode) ? "ok" : "missing-uri";
}

function googleError() {
  const encoded = new URL(input.trim()).searchParams.get("authError") ?? "";
  return Buffer.from(encoded, "base64url").toString("latin1").match(/[a-z]+(?:_[a-z]+)+/)?.[0] ?? "unknown";
}

if (mode === "--url") console.log(json(input)?.url ?? "");
else if (mode === "--error") console.log(googleError());
else console.log(clientFile());
