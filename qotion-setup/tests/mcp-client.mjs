// Test only. Calls one MCP tool from the host and prints the result text.
//   QOTION_TOKEN=... node mcp-client.mjs <port> <tool> '<json arguments>'
const [port, name, args] = process.argv.slice(2);
const res = await fetch(`http://127.0.0.1:${port}/mcp`, {
  method: "POST",
  headers: {
    "content-type": "application/json",
    accept: "application/json, text/event-stream",
    authorization: `Bearer ${process.env.QOTION_TOKEN}`,
  },
  body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: JSON.parse(args) } }),
});
const body = await res.json();
console.log(body.error ? JSON.stringify(body.error) : JSON.stringify(body.result.structuredContent ?? body.result.content));
process.exit(body.error || body.result.isError ? 1 : 0);
