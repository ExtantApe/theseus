// Loaded with `node --import` before the board in no-send.test.mjs. Every way Node has of
// reaching out (sockets, HTTP clients, DNS, fetch, child processes) is replaced with one that
// writes OUTBOUND to stderr and throws. The board's own listening socket isn't affected.
import { writeSync } from 'node:fs'
import { syncBuiltinESMExports, createRequire } from 'node:module'

const require = createRequire(import.meta.url)
const trap = name => function () {
  writeSync(2, `OUTBOUND ${name}\n`)
  throw new Error(`outbound call blocked in test: ${name}`)
}
const stub = (mod, names, label) => { for (const n of names) if (typeof mod[n] === 'function') mod[n] = trap(`${label}.${n}`) }

const net = require('node:net')
stub(net, ['connect', 'createConnection'], 'net')
net.Socket.prototype.connect = trap('net.Socket.connect')
stub(require('node:tls'), ['connect'], 'tls')
stub(require('node:http'), ['request', 'get'], 'http')
stub(require('node:https'), ['request', 'get'], 'https')
stub(require('node:http2'), ['connect'], 'http2')
stub(require('node:dgram'), ['createSocket'], 'dgram')
const dns = require('node:dns')
const realLookup = dns.lookup
stub(dns, Object.keys(dns).filter(k => /^(lookup|resolve)/.test(k)), 'dns')
// server.listen(port, '127.0.0.1') runs the literal address through dns.lookup, which answers
// from the string itself without asking any server. That one address is let through.
const trappedLookup = dns.lookup
dns.lookup = function (host, ...rest) { return host === '127.0.0.1' ? realLookup.call(this, host, ...rest) : trappedLookup.call(this, host, ...rest) }
stub(dns.promises, Object.keys(dns.promises).filter(k => /^(lookup|resolve)/.test(k)), 'dns.promises')
stub(require('node:child_process'), ['spawn', 'spawnSync', 'exec', 'execSync', 'execFile', 'execFileSync', 'fork'], 'child_process')
syncBuiltinESMExports()
globalThis.fetch = trap('fetch')
globalThis.WebSocket = trap('WebSocket')
globalThis.EventSource = trap('EventSource')
