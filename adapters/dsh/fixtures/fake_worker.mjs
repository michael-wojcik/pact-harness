#!/usr/bin/env node
// A fake warm worker for the startup-branch witnesses: it speaks the worker
// wire protocol over the socket named in --socket, and it fails on the FIRST
// generation so the client must retry. STUB_MODE=stale answers the startup ping
// with a stale-tree reply; STUB_MODE=timeout never answers the first ping.
// Every later generation answers normally. The spawn count lives in STUB_STATE.
import net from 'node:net';
import fs from 'node:fs';

const args = process.argv.slice(2);
const socket = args[args.indexOf('--socket') + 1];
const stateRoot = process.env.STUB_STATE;
const mode = process.env.STUB_MODE;
const counter = stateRoot + '/stub-count';
let count = 0;
try {
  count = Number(fs.readFileSync(counter, 'utf8'));
} catch {
  count = 0;
}
count += 1;
fs.writeFileSync(counter, String(count));
const first = count === 1;
try {
  fs.unlinkSync(socket);
} catch {
  // no stale path
}

const server = net.createServer((connection) => {
  let data = '';
  connection.on('data', (chunk) => {
    data += chunk;
    const newline = data.indexOf('\n');
    if (newline === -1) return;
    const request = JSON.parse(data.slice(0, newline));
    if (process.env.STUB_REQUEST_LOG && request.type !== 'ping') {
      fs.appendFileSync(process.env.STUB_REQUEST_LOG, JSON.stringify(request) + '\n');
    }
    if (first && mode === 'timeout') return;
    if (first && mode === 'stale' && request.type === 'ping') {
      connection.end(
        JSON.stringify({
          type: 'ping',
          status: 'stale-tree',
          started_digest: 'a',
          current_digest: 'b',
        }) + '\n',
      );
      return;
    }
    if (request.type === 'ping') {
      connection.end(JSON.stringify({ type: 'ping', status: 'ok', digest: 'd', pin: {} }) + '\n');
      return;
    }
    if (mode === 'legacy_response' || mode === 'old_worker') {
      // A pre-negotiation worker (or a legacy-shaped response) carries no
      // protocol banner. New JS must reject it explicitly, not use it.
      connection.end(
        JSON.stringify({
          type: 'evaluate',
          status: 'ok',
          envelope: { v: 1, meta: {}, directives: [] },
        }) + '\n',
      );
      return;
    }
    if (mode === 'malformed_banner') {
      connection.end(
        JSON.stringify({
          type: 'evaluate',
          status: 'ok',
          protocol: { envelopeVersions: 'not-an-array', directives: ['turn_stop'] },
          envelope: { v: 1, meta: {}, directives: [] },
        }) + '\n',
      );
      return;
    }
    connection.end(
      JSON.stringify({
        status: 'ok',
        protocol: { envelopeVersions: [1, 2], directives: ['turn_stop'] },
        envelope: { v: 1, meta: {}, directives: [] },
      }) + '\n',
    );
  });
});
server.listen(socket);
