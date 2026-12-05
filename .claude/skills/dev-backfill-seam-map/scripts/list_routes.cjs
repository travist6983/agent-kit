#!/usr/bin/env node
'use strict';
// Boots the app without a port and prints its routes as JSON: method, path, where the handler's
// source is, the modules the handler names (with their import closure) and the edges it calls.
// No model, no guessing: routes come from the router's own table, locations from the engine.
// Usage: node list_routes.cjs <app-root>
const path = require('node:path');
const fs = require('node:fs');
const net = require('node:net');
const inspector = require('node:inspector');

const root = path.resolve(process.argv[2] || '.');
const config = JSON.parse(fs.readFileSync(path.join(root, 'backfill.config.json'), 'utf8'));
const notes = [];

net.Server.prototype.listen = function () {
  throw new Error('the app listens on a port when it is built; the foundation stage has to remove that');
};
const refuse = (what) => new Proxy({}, { get: (_, key) => (key === 'then' ? undefined : () => { throw new Error(what + ' used while building the app'); }) });

const session = new inspector.Session();
session.connect();
const scripts = {};
session.on('Debugger.scriptParsed', (m) => { scripts[m.params.scriptId] = m.params.url; });
const post = (method, params) => new Promise((ok, no) => session.post(method, params, (e, r) => (e ? no(e) : ok(r))));

async function locate(fn) {
  globalThis.__backfill_fn = fn;
  const { result } = await post('Runtime.evaluate', { expression: 'globalThis.__backfill_fn' });
  const props = await post('Runtime.getProperties', { objectId: result.objectId });
  const loc = (props.internalProperties || []).find((p) => p.name === '[[FunctionLocation]]');
  if (!loc) return null;
  const url = scripts[loc.value.value.scriptId] || '';
  const file = url.startsWith('file://') ? require('node:url').fileURLToPath(url) : url;
  const start = loc.value.value.lineNumber + 1;
  return { file, line_start: start, line_end: start + String(fn).split('\n').length - 1 };
}

const inApp = (file) => file.startsWith(root + path.sep) && !file.includes(path.sep + 'node_modules' + path.sep);
const rel = (file) => path.relative(root, file).split(path.sep).join('/');

// name -> file, for every relative require or import in a source file
function bindings(file) {
  const src = fs.readFileSync(file, 'utf8');
  const out = [];
  const re = /(?:const|let|var|import)\s+(\{[^}]*\}|[\w$]+)\s*(?:=\s*require\(\s*|from\s+)['"](\.[^'"]+)['"]/g;
  for (let m; (m = re.exec(src)); ) {
    let target;
    try { target = require.resolve(path.resolve(path.dirname(file), m[2])); } catch { continue; }
    const names = m[1].startsWith('{') ? m[1].slice(1, -1).split(',').map((s) => s.split(/:|\bas\b/).pop().trim()).filter(Boolean) : [m[1]];
    out.push({ names, target });
  }
  return out;
}

function closure(start) {
  const seen = new Set();
  const todo = [...start];
  while (todo.length) {
    const file = todo.pop();
    if (seen.has(file) || !inApp(file)) continue;
    seen.add(file);
    for (const b of bindings(file)) todo.push(b.target);
  }
  return [...seen];
}

function routers(app) {
  const found = [];
  for (const mw of app.middleware || []) if (mw.router && !found.includes(mw.router)) found.push(mw.router);
  return found;
}

(async () => {
  await post('Debugger.enable');
  const entry = path.join(root, config.app_entry);
  const createApp = require(entry)[config.create_app];
  if (typeof createApp !== 'function') throw new Error(config.app_entry + ' does not export ' + config.create_app + '()');
  const edgeNames = Object.keys(config.edge_modules || {});
  const edges = Object.fromEntries(edgeNames.map((n) => [n, refuse('edge ' + n)]));
  const app = createApp({ db: refuse('the database'), edges });
  const all = routers(app);
  if (all.length === 0) throw new Error('no router found on the app (looked for koa-router middleware)');
  const edgeFiles = Object.fromEntries(edgeNames.map((n) => [path.join(root, config.edge_modules[n]), n]));
  // App-level middleware runs for every route: the error handler, auth, parsing. Its source is
  // part of what every route reaches.
  const middleware = [];
  for (const mw of app.middleware || []) {
    if (mw.router) continue;
    const loc = await locate(mw);
    if (loc && inApp(loc.file)) middleware.push({ path: rel(loc.file), line_start: loc.line_start, line_end: loc.line_end });
  }
  const routes = [];
  for (const router of all) {
    for (const layer of router.stack) {
      const methods = layer.methods.filter((m) => m !== 'HEAD');
      if (methods.length === 0) continue;
      const fn = layer.stack[layer.stack.length - 1];
      const loc = await locate(fn);
      if (!loc || !inApp(loc.file)) { notes.push('no source location for ' + methods.join(',') + ' ' + layer.path); continue; }
      const text = String(fn);
      const named = bindings(loc.file).filter((b) => b.names.some((n) => new RegExp('(^|[^\\w$.])' + n.replace(/\$/g, '\\$') + '\\b').test(text)));
      const files = closure(named.map((b) => b.target)).filter((f) => f !== loc.file);
      const called = edgeNames.filter((n) => new RegExp('\\bedges\\s*\\.\\s*' + n + '\\b').test(text) || files.some((f) => edgeFiles[f] === n));
      for (const method of methods) {
        routes.push({
          method, path: String(layer.path),
          handler: { path: rel(loc.file), line_start: loc.line_start, line_end: loc.line_end },
          modules: files.filter((f) => !edgeFiles[f]).map(rel).sort(),
          edges: called.sort(),
        });
      }
    }
  }
  process.stdout.write(JSON.stringify({ routes, middleware, notes }) + '\n');
  process.exit(0);
})().catch((err) => {
  process.stdout.write(JSON.stringify({ error: String(err.message || err) }) + '\n');
  process.exit(1);
});
