// Reads Tailscale's state on stdin and decides which HTTPS port Qotion may use.
//   plan <appPort> [preferredPort]   prints HOST= and PORT=, or ERROR=
//   verify <appPort> <httpsPort>     prints ok, missing, taken or public
import { readFileSync } from "node:fs";

const [mode, appPort, wanted] = process.argv.slice(2);
const { status, serve } = JSON.parse(readFileSync(0, "utf8"));
const HTTPS_PORTS = ["443", "8443", "10000"];

const configs = [serve ?? {}, ...Object.values(serve?.Foreground ?? {})];
const host = (status?.CertDomains?.[0] ?? status?.Self?.DNSName ?? "").replace(/\.$/, "");

const inUse = (port) => configs.some((c) => c.TCP?.[port] !== undefined);
const isPublic = (port) => configs.some((c) => c.AllowFunnel?.[`${host}:${port}`] === true);
const isOurs = (port) => {
  const handlers = serve?.Web?.[`${host}:${port}`]?.Handlers ?? {};
  const target = (handlers["/"]?.Proxy ?? "").replace(/\/$/, "");
  return [`http://127.0.0.1:${appPort}`, `http://localhost:${appPort}`].includes(target);
};

function plan() {
  if (status?.BackendState !== "Running") return "ERROR=Tailscale is not connected. Open Tailscale and sign in.";
  if (!status.CertDomains?.length) {
    return "ERROR=HTTPS is off for your tailnet. Turn on MagicDNS and HTTPS Certificates at https://login.tailscale.com/admin/dns";
  }
  const order = [...new Set([wanted, ...HTTPS_PORTS])].filter((p) => HTTPS_PORTS.includes(p));
  const port = order.find((p) => isOurs(p) && !isPublic(p)) ?? order.find((p) => !inUse(p) && !isPublic(p));
  if (port === undefined) return "ERROR=Tailscale ports 443, 8443 and 10000 are all taken or open to the internet.";
  return `HOST=${host}\nPORT=${port}`;
}

function verify() {
  if (isPublic(wanted)) return "public";
  if (isOurs(wanted)) return "ok";
  return inUse(wanted) ? "taken" : "missing";
}

console.log(mode === "plan" ? plan() : verify());
