'use strict';
// Church copy review engine launcher.
//
// Claude's desktop app runs this file with its own built-in Node, so the church computer needs nothing
// installed. The first time, it downloads a pinned copy of uv (checked against its SHA-256), and uv fetches
// Python and the engine's locked packages. After that the engine starts in a second or two, offline.
//
// While the engine warms up, this launcher answers Claude's handshake and tool list itself, so a slow first
// download never times out the connection. Tool calls made during warm-up wait for the engine, then run.

const fs = require('fs');
const path = require('path');
const os = require('os');
const http = require('http');
const https = require('https');
const tls = require('tls');
const crypto = require('crypto');
const zlib = require('zlib');
const readline = require('readline');
const { spawn } = require('child_process');

const HERE = __dirname;
const ROOT = path.resolve(HERE, '..');
const PINS = readJson(path.join(HERE, 'pins.json'));
const TOOLS = readJson(path.join(HERE, 'tools.json'));
const SERVER_INFO = { name: 'copy-review-engine', version: TOOLS.engine_version || '0' };
const INIT_ID = 'copy-review-launcher-init';
const RETRY_MS = 20000;
const DATA = dataDir();
fs.mkdirSync(DATA, { recursive: true });
const LOG = path.join(DATA, 'launcher.log');

// ---------------------------------------------------------------- small helpers

function readJson(p) {
  return JSON.parse(fs.readFileSync(p, 'utf8'));
}

function dataDir() {
  if (process.env.COPY_REVIEW_DATA) return process.env.COPY_REVIEW_DATA;
  const home = os.homedir();
  if (process.platform === 'win32') {
    return path.join(process.env.LOCALAPPDATA || path.join(home, 'AppData', 'Local'), 'ChurchCopyReview');
  }
  if (process.platform === 'darwin') return path.join(home, 'Library', 'Application Support', 'ChurchCopyReview');
  return path.join(process.env.XDG_DATA_HOME || path.join(home, '.local', 'share'), 'church-copy-review');
}

function log(...parts) {
  const line = `${new Date().toISOString()} ${parts.join(' ')}\n`;
  try {
    if (fs.existsSync(LOG) && fs.statSync(LOG).size > 1000000) fs.renameSync(LOG, LOG + '.old');
    fs.appendFileSync(LOG, line);
  } catch (_) { /* logging must never stop the engine */ }
  process.stderr.write(line);
}

function write(obj) {
  process.stdout.write((typeof obj === 'string' ? obj : JSON.stringify(obj)) + '\n');
}

function reply(id, result) {
  write({ jsonrpc: '2.0', id, result });
}

function replyError(id, code, message) {
  write({ jsonrpc: '2.0', id, error: { code, message } });
}

function idKey(id) {
  return `${typeof id}:${id}`;
}

// ---------------------------------------------------------------- downloads (proxy and system certificates aware)

function caList() {
  if (typeof tls.getCACertificates !== 'function') return undefined; // older Node: its defaults plus NODE_EXTRA_CA_CERTS
  const take = (kind) => { try { return tls.getCACertificates(kind); } catch (_) { return []; } };
  // "system" lets a church network's filtering certificate work, like a browser would.
  return [...take('default'), ...take('system'), ...take('extra')];
}

function proxyFor(url) {
  const host = new URL(url).hostname;
  const skip = (process.env.NO_PROXY || process.env.no_proxy || '').split(',').map((s) => s.trim()).filter(Boolean);
  if (skip.some((n) => n === '*' || host === n.replace(/^\./, '') || host.endsWith(n.startsWith('.') ? n : '.' + n))) return null;
  const p = process.env.HTTPS_PROXY || process.env.https_proxy;
  return p ? new URL(p) : null;
}

function tunnel(proxy, host, port, ca) {
  return new Promise((resolve, reject) => {
    const headers = { Host: `${host}:${port}` };
    if (proxy.username) {
      const auth = `${decodeURIComponent(proxy.username)}:${decodeURIComponent(proxy.password)}`;
      headers['Proxy-Authorization'] = 'Basic ' + Buffer.from(auth).toString('base64');
    }
    const mod = proxy.protocol === 'https:' ? https : http;
    const req = mod.request({
      host: proxy.hostname, port: proxy.port || (proxy.protocol === 'https:' ? 443 : 80),
      method: 'CONNECT', path: `${host}:${port}`, headers, ca,
    });
    req.on('connect', (res, socket) => (res.statusCode === 200 ? resolve(socket)
      : reject(new Error(`the network proxy refused the download (${res.statusCode})`))));
    req.on('error', reject);
    req.setTimeout(30000, () => req.destroy(new Error('the network proxy timed out')));
    req.end();
  });
}

async function get(url, redirects = 0) {
  if (redirects > 8) throw new Error('too many redirects');
  const u = new URL(url);
  const ca = caList();
  const opts = { method: 'GET', headers: { 'User-Agent': 'church-copy-review-launcher' }, ca, timeout: 120000 };
  const proxy = proxyFor(url);
  if (proxy) {
    const socket = await tunnel(proxy, u.hostname, u.port || 443, ca);
    opts.agent = false;
    opts.createConnection = () => tls.connect({ socket, servername: u.hostname, ca });
  }
  return new Promise((resolve, reject) => {
    const req = https.request(u, opts, (res) => {
      if ([301, 302, 303, 307, 308].includes(res.statusCode) && res.headers.location) {
        res.resume();
        resolve(get(new URL(res.headers.location, u).toString(), redirects + 1));
        return;
      }
      if (res.statusCode !== 200) {
        res.resume();
        reject(new Error(`${u.hostname} answered ${res.statusCode}`));
        return;
      }
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => resolve(Buffer.concat(chunks)));
      res.on('error', reject);
    });
    req.on('timeout', () => req.destroy(new Error(`the download from ${u.hostname} timed out`)));
    req.on('error', reject);
    req.end();
  });
}

// ---------------------------------------------------------------- archives (no tar or unzip needed on the computer)

function fromTarGz(buf, want) {
  const tar = zlib.gunzipSync(buf);
  let off = 0;
  let longName = null;
  while (off + 512 <= tar.length) {
    const hdr = tar.subarray(off, off + 512);
    if (hdr.every((b) => b === 0)) break;
    const field = (a, b) => hdr.subarray(a, b).toString('utf8').replace(/\0[\s\S]*$/, '');
    let name = field(0, 100);
    const prefix = field(345, 500);
    if (prefix) name = `${prefix}/${name}`;
    if (longName) { name = longName; longName = null; }
    const size = parseInt(field(124, 136).trim() || '0', 8);
    const type = hdr[156] === 0 ? '0' : String.fromCharCode(hdr[156]);
    const body = tar.subarray(off + 512, off + 512 + size);
    off += 512 + Math.ceil(size / 512) * 512;
    if (type === 'L') { longName = body.toString('utf8').replace(/\0[\s\S]*$/, ''); continue; }
    if (type === '0' && path.posix.basename(name) === want) return Buffer.from(body);
  }
  throw new Error(`${want} wasn't in the download`);
}

function fromZip(buf, want) {
  let end = -1;
  for (let i = buf.length - 22; i >= Math.max(0, buf.length - 65557); i--) {
    if (buf.readUInt32LE(i) === 0x06054b50) { end = i; break; }
  }
  if (end < 0) throw new Error('the download is not a zip file');
  const count = buf.readUInt16LE(end + 10);
  let p = buf.readUInt32LE(end + 16);
  for (let n = 0; n < count; n++) {
    if (buf.readUInt32LE(p) !== 0x02014b50) throw new Error('the zip file is damaged');
    const method = buf.readUInt16LE(p + 10);
    const size = buf.readUInt32LE(p + 20);
    const nameLen = buf.readUInt16LE(p + 28);
    const skip = nameLen + buf.readUInt16LE(p + 30) + buf.readUInt16LE(p + 32);
    const local = buf.readUInt32LE(p + 42);
    const name = buf.subarray(p + 46, p + 46 + nameLen).toString('utf8');
    p += 46 + skip;
    if (path.posix.basename(name) !== want) continue;
    const start = local + 30 + buf.readUInt16LE(local + 26) + buf.readUInt16LE(local + 28);
    const data = buf.subarray(start, start + size);
    if (method === 0) return Buffer.from(data);
    if (method === 8) return zlib.inflateRawSync(data);
    throw new Error(`unsupported zip compression (${method})`);
  }
  throw new Error(`${want} wasn't in the download`);
}

// ---------------------------------------------------------------- pinned tools (uv and Vale)

// Download one pinned program, check its SHA-256, and keep it in the data folder. Nothing unverified runs.
async function ensureTool(name, version, assets, urlFor, exeName) {
  const key = `${process.platform}-${process.arch}`;
  const asset = assets[key];
  if (!asset) throw new Error(`this kind of computer (${key}) isn't supported yet`);
  const exe = process.platform === 'win32' ? `${exeName}.exe` : exeName;
  const dir = path.join(DATA, name, version);
  const target = path.join(dir, exe);
  if (fs.existsSync(target) && fs.existsSync(target + '.ok')) return target;
  log(`first-time setup: downloading ${name} ${version} for ${key}`);
  const buf = await get(urlFor(asset.file));
  const sum = crypto.createHash('sha256').update(buf).digest('hex');
  if (sum !== asset.sha256) throw new Error(`the downloaded ${name} didn't match its checksum, so it wasn't used`);
  const bin = asset.file.endsWith('.zip') ? fromZip(buf, exe) : fromTarGz(buf, exe);
  fs.mkdirSync(dir, { recursive: true });
  const tmp = `${target}.${process.pid}.tmp`;
  fs.writeFileSync(tmp, bin, { mode: 0o755 });
  fs.renameSync(tmp, target);
  fs.writeFileSync(target + '.ok', sum);
  return target;
}

async function ensureUv() {
  if (process.env.COPY_REVIEW_UV) return process.env.COPY_REVIEW_UV; // for development
  return ensureTool('uv', PINS.uv_version, PINS.uv_assets,
    (f) => `https://github.com/astral-sh/uv/releases/download/${PINS.uv_version}/${f}`, 'uv');
}

async function ensureVale() {
  if (process.env.VALE_BIN) return process.env.VALE_BIN; // for development
  return ensureTool('vale', PINS.vale_version, PINS.vale_assets,
    (f) => `https://github.com/errata-ai/vale/releases/download/v${PINS.vale_version}/${f}`, 'vale');
}

// ---------------------------------------------------------------- the engine process

let state = 'starting'; // starting | ready | failed
let failReason = '';
let child = null;
let clientInit = null;
let engineInitSent = false;
let lastStart = 0;
let everReady = fs.existsSync(path.join(DATA, 'ready'));
const queue = [];
const inflight = new Map();

function startEngine() {
  lastStart = Date.now();
  state = 'starting';
  failReason = '';
  engineInitSent = false;
  Promise.all([ensureUv(), ensureVale()]).then(([uv, vale]) => {
    const env = {
      ...process.env,
      COPY_REVIEW_DATA: DATA,
      VALE_BIN: vale,
      UV_CACHE_DIR: path.join(DATA, 'cache'),
      UV_PYTHON_INSTALL_DIR: path.join(DATA, 'python'),
      UV_PYTHON_PREFERENCE: 'only-managed',
      UV_NO_PROGRESS: '1',
      UV_SYSTEM_CERTS: '1',
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
    };
    for (const k of ['VIRTUAL_ENV', 'PYTHONPATH', 'PYTHONHOME', 'CONDA_PREFIX', 'UV_PROJECT_ENVIRONMENT']) delete env[k];
    const script = path.join(ROOT, 'engine', 'server.py');
    log(everReady ? 'starting the engine' : 'first-time setup: getting Python and the engine (a minute or two)');
    const c = spawn(uv, ['run', '--quiet', '--frozen', '--script', script],
      { env, cwd: DATA, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true });
    child = c;
    const tail = [];
    c.stderr.on('data', (d) => {
      const s = d.toString();
      tail.push(s);
      if (tail.length > 30) tail.shift();
      try { fs.appendFileSync(LOG, s); } catch (_) { /* ignore */ }
    });
    readline.createInterface({ input: c.stdout }).on('line', (line) => fromEngine(c, line));
    c.stdin.on('error', () => {});
    c.on('error', (e) => engineDown(c, `the engine couldn't start: ${e.message}`));
    c.on('exit', (code, sig) => engineDown(c, describeExit(code, sig, tail.join(''))));
    initEngine();
  }).catch((e) => {
    log('setup failed:', e.message);
    fail(`The review engine's first-time setup needs the internet and couldn't finish: ${e.message}. `
      + 'Check the connection and try again.');
  });
}

function describeExit(code, sig, stderr) {
  const detail = stderr.trim().split(/\r?\n/).slice(-3).join(' ').slice(-300);
  if (!everReady) {
    return 'The review engine\'s first-time setup couldn\'t finish downloading Python and its packages. '
      + `Check the internet connection and try again. (${detail || `exit ${sig || code}`})`;
  }
  return `The review engine stopped unexpectedly (${detail || `exit ${sig || code}`}). Try again.`;
}

function initEngine() {
  if (!child || !clientInit || engineInitSent) return;
  engineInitSent = true;
  send({ jsonrpc: '2.0', id: INIT_ID, method: 'initialize', params: clientInit });
}

function send(msg) {
  if (!child) return false;
  try { child.stdin.write(JSON.stringify(msg) + '\n'); return true; } catch (_) { return false; }
}

function toEngine(msg) {
  if (msg.method && msg.id !== undefined) inflight.set(idKey(msg.id), msg.id);
  send(msg);
}

function fromEngine(c, line) {
  if (c !== child) return;
  let msg;
  try { msg = JSON.parse(line); } catch (_) { log('engine:', line); return; } // never pass non-protocol text on
  if (msg.id === INIT_ID && !msg.method) {
    if (msg.error) { fail(`The review engine didn't start: ${msg.error.message}`); return; }
    send({ jsonrpc: '2.0', method: 'notifications/initialized' });
    state = 'ready';
    if (!everReady) {
      everReady = true;
      try { fs.writeFileSync(path.join(DATA, 'ready'), new Date().toISOString()); } catch (_) { /* ignore */ }
    }
    log('engine ready');
    while (queue.length) toEngine(queue.shift());
    return;
  }
  if (msg.id !== undefined && !msg.method) inflight.delete(idKey(msg.id));
  write(line);
}

function engineDown(c, reason) {
  if (c !== child) return;
  child = null;
  log(reason);
  fail(reason);
}

function unavailable(id) {
  reply(id, {
    content: [{ type: 'text', text: JSON.stringify({ status: 'engine_unavailable', error: failReason }) }],
    isError: true,
  });
}

function fail(reason) {
  state = 'failed';
  failReason = reason;
  for (const m of queue.splice(0)) if (m.id !== undefined) unavailable(m.id);
  for (const id of inflight.values()) unavailable(id);
  inflight.clear();
}

// ---------------------------------------------------------------- messages from Claude

function fromClient(line) {
  if (!line.trim()) return;
  let msg;
  try { msg = JSON.parse(line); } catch (_) { return; }
  for (const m of Array.isArray(msg) ? msg : [msg]) handle(m);
}

function handle(msg) {
  if (msg.method === 'initialize') {
    clientInit = msg.params || {};
    reply(msg.id, {
      protocolVersion: clientInit.protocolVersion || '2025-06-18',
      capabilities: { tools: { listChanged: false } },
      serverInfo: SERVER_INFO,
      instructions: TOOLS.instructions || '',
    });
    initEngine();
    return;
  }
  if (msg.method === 'notifications/initialized') return; // the engine gets its own
  if (state === 'ready') { toEngine(msg); return; }
  if (msg.method === 'ping') { reply(msg.id, {}); return; }
  if (msg.method === 'tools/list') { reply(msg.id, { tools: TOOLS.tools }); return; }
  if (msg.method === 'notifications/cancelled') {
    const id = msg.params && msg.params.requestId;
    const i = queue.findIndex((q) => q.id === id);
    if (i >= 0) queue.splice(i, 1);
    return;
  }
  if (!msg.method || msg.id === undefined) return; // nothing else matters before the engine is up
  if (msg.method !== 'tools/call') { replyError(msg.id, -32601, `Not available: ${msg.method}`); return; }
  if (state === 'failed') {
    if (Date.now() - lastStart < RETRY_MS) { unavailable(msg.id); return; }
    queue.push(msg);
    startEngine();
    return;
  }
  queue.push(msg);
}

function shutdown() {
  if (child) {
    const c = child;
    child = null;
    try { c.stdin.end(); } catch (_) { /* ignore */ }
    setTimeout(() => { try { c.kill(); } catch (_) { /* ignore */ } process.exit(0); }, 1500).unref();
  }
  setTimeout(() => process.exit(0), 2000).unref();
}

readline.createInterface({ input: process.stdin }).on('line', fromClient).on('close', shutdown);
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);
startEngine();
