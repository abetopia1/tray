// Adds or removes the qotion entry in claude_desktop_config.json. Reads the file on stdin, prints the new one.
//   add <mcpUrl> | remove
import { readFileSync } from "node:fs";

const MCP_REMOTE = "mcp-remote@0.17.4";
const [mode, url] = process.argv.slice(2);
const text = readFileSync(0, "utf8").trim();
const config = text === "" ? {} : JSON.parse(text);
if (typeof config !== "object" || config === null || Array.isArray(config)) throw new Error("not a JSON object");

if (mode === "add") {
  config.mcpServers = { ...config.mcpServers, qotion: { command: "npx", args: ["-y", MCP_REMOTE, url] } };
} else if (config.mcpServers) {
  delete config.mcpServers.qotion;
}
process.stdout.write(`${JSON.stringify(config, null, 2)}\n`);
