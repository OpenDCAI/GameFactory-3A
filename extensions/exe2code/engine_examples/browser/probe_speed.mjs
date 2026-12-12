#!/usr/bin/env node
// Sample one live page expression over the Chrome DevTools Protocol.
//
// Start the browser with a CDP port first, for example:
//   /Applications/Chromium.app/Contents/MacOS/Chromium --remote-debugging-port=9222
//
// Then:
//   PAGE_MATCH='127.0.0.1:8080' \
//   SAMPLE_EXPR='({ t: performance.now(), speed: window.game.speed })' \
//   OUT=probe.csv node probe_speed.mjs
//
// Variables (all optional except PAGE_MATCH and SAMPLE_EXPR):
//   CDP_ENDPOINT   default http://127.0.0.1:9222
//   PAGE_MATCH     substring of the page URL; use PAGE_INDEX to disambiguate
//   PAGE_INDEX     default 0
//   SAMPLE_EXPR    a single JavaScript expression; JSON.stringify must accept it
//   READY_EXPR     predicate polled before sampling, for example '!!window.game'
//   INTERVAL_MS    default 250
//   SAMPLES        default 45
//   OUT            default probe.csv; use - to write to stdout
//   RELOAD         default 0; 1 reloads the page before sampling
//   TIMEOUT_MS     readiness timeout, default 15000
//
// Node.js >= 22 for global fetch and WebSocket. No dependencies.

import { writeFileSync } from 'node:fs';

const env = process.env;
const endpoint = (env.CDP_ENDPOINT || 'http://127.0.0.1:9222').replace(/\/+$/, '');
const pageMatch = env.PAGE_MATCH || '';
const sampleExpr = env.SAMPLE_EXPR || '';
const readyExpr = env.READY_EXPR || '';
const pageIndex = Number(env.PAGE_INDEX || 0);
const intervalMs = Number(env.INTERVAL_MS || 250);
const sampleCount = Number(env.SAMPLES || 45);
const outPath = env.OUT || 'probe.csv';
const reload = env.RELOAD === '1';
const timeoutMs = Number(env.TIMEOUT_MS || 15000);

function die(message) {
  process.stderr.write(`error: ${message}\n`);
  process.exit(1);
}

if (typeof WebSocket === 'undefined') die('Node.js 22 or newer is required (global WebSocket)');
if (!pageMatch) die('PAGE_MATCH is required: a substring of the target page URL');
if (!sampleExpr) die('SAMPLE_EXPR is required: a single JavaScript expression');

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const listResponse = await fetch(`${endpoint}/json/list`);
if (!listResponse.ok) die(`CDP discovery failed: HTTP ${listResponse.status} at ${endpoint}`);
const targets = await listResponse.json();
const pages = targets.filter((target) => target.type === 'page' && target.url.includes(pageMatch));
if (pages.length === 0) {
  const urls = targets.filter((target) => target.type === 'page').map((target) => `  ${target.url}`);
  die(`no page matches ${JSON.stringify(pageMatch)}. Open pages:\n${urls.join('\n') || '  (none)'}`);
}
const target = pages[pageIndex];
if (!target) die(`PAGE_INDEX ${pageIndex} is out of range (${pages.length} match)`);

const socket = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
  socket.onopen = resolve;
  socket.onerror = () => reject(new Error(`cannot attach to ${target.url}`));
});

let nextId = 0;
const pending = new Map();
socket.onmessage = (event) => {
  const message = JSON.parse(event.data);
  if (message.id && pending.has(message.id)) {
    pending.get(message.id)(message);
    pending.delete(message.id);
  }
};

function send(method, params = {}) {
  const id = (nextId += 1);
  return new Promise((resolve, reject) => {
    pending.set(id, (message) => {
      if (message.error) reject(new Error(`${method}: ${JSON.stringify(message.error)}`));
      else resolve(message.result);
    });
    socket.send(JSON.stringify({ id, method, params }));
  });
}

async function evaluate(expression) {
  const result = await send('Runtime.evaluate', {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (result.exceptionDetails) {
    const description = result.exceptionDetails.exception?.description || 'evaluation failed';
    throw new Error(description);
  }
  return result.result.value;
}

process.on('SIGINT', () => {
  socket.close();
  process.exit(130);
});

await send('Page.enable');
await send('Runtime.enable');
await send('Page.bringToFront').catch(() => {});
if (reload) await send('Page.reload', { ignoreCache: true });

if (readyExpr) {
  const deadline = Date.now() + timeoutMs;
  let ready = false;
  while (Date.now() < deadline) {
    ready = await evaluate(`Boolean(${readyExpr})`).catch(() => false);
    if (ready) break;
    await sleep(100);
  }
  if (!ready) die(`READY_EXPR did not become true within ${timeoutMs} ms`);
}

function flatten(value) {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    return { value };
  }
  return value;
}

function csvCell(value) {
  if (value === undefined || value === null) return '';
  const text = typeof value === 'object' ? JSON.stringify(value) : String(value);
  return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

const rows = [];
const columns = [];
const startedAt = Date.now();

for (let index = 0; index < sampleCount; index += 1) {
  const raw = await evaluate(`JSON.stringify(${sampleExpr})`);
  if (typeof raw !== 'string') {
    die('SAMPLE_EXPR is not JSON-serializable; return a plain object or primitive');
  }
  const flat = flatten(JSON.parse(raw));
  for (const key of Object.keys(flat)) {
    if (!columns.includes(key)) columns.push(key);
  }
  rows.push({ sample: index, wall_ms: Date.now() - startedAt, ...flat });
  if (index + 1 < sampleCount) await sleep(intervalMs);
}

const header = ['sample', 'wall_ms', ...columns];
const csv = [
  header.join(','),
  ...rows.map((row) => header.map((key) => csvCell(row[key])).join(',')),
].join('\n');

if (outPath === '-') {
  process.stdout.write(`${csv}\n`);
} else {
  writeFileSync(outPath, `${csv}\n`, 'utf8');
}

const elapsed = Date.now() - startedAt;
process.stdout.write(
  `sampled ${rows.length} x ${intervalMs} ms from ${target.url}\n`
  + `elapsed ${elapsed} ms (${(rows.length / (elapsed / 1000)).toFixed(2)} samples/s)\n`
  + `columns ${columns.join(', ')}\n`,
);
process.stdout.write(`first ${JSON.stringify(rows[0])}\n`);
process.stdout.write(`last  ${JSON.stringify(rows[rows.length - 1])}\n`);
if (outPath !== '-') process.stdout.write(`wrote ${outPath}\n`);

socket.close();
