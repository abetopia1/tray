// Test only. Plays the part of Tailscale's https listener: TLS on 127.0.0.1:<port>, forwarded to <target port>.
//   node https-front.mjs <port> <target port> <key.pem> <cert.pem>
import { readFileSync } from "node:fs";
import { connect } from "node:net";
import { createServer } from "node:tls";

const [port, target, key, cert] = process.argv.slice(2);
createServer({ key: readFileSync(key), cert: readFileSync(cert) }, (client) => {
  const app = connect(Number(target), "127.0.0.1");
  client.pipe(app).pipe(client);
  client.on("error", () => app.destroy());
  app.on("error", () => client.destroy());
}).listen(Number(port), "127.0.0.1");
