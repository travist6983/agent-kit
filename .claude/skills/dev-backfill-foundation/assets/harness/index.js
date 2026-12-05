'use strict';
// The backfill test harness. A test file imports this module and nothing else.
//
//   const { scenario, assert } = require('../../harness');
//   scenario('C1: an empty cart is refused', async (h) => {
//     const account = await h.make.account();
//     const res = await h.request('POST', '/orders', { body: { account_id: account.id, items: [] } });
//     assert.strictEqual(res.status, 400);
//     assert.deepStrictEqual(await h.rows('SELECT id FROM orders'), []);
//     assert.deepStrictEqual(h.outbound('payment'), []);
//   });
//
// A test can see three things, the same three a caller could: the response (h.request), the
// database rows (h.rows) and the calls that left the process (h.outbound). It cannot reach
// inside the app, so it cannot mock it or assert on its internals.
const guard = require('./guard');
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { Client } = require('pg');
const inject = require('light-my-request');
const { txPool } = require('./txpool');
const { factories } = require('./factories');
const { buildApp, edgeDefaults } = require('./adapter');

const config = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'backfill.config.json'), 'utf8'));

// One database per StrykerJS worker, so parallel mutants never wait on each other's locks.
function databaseUrl() {
  const url = new URL(config.database.url);
  const worker = process.env.STRYKER_MUTATOR_WORKER;
  if (worker !== undefined) url.pathname += '_w' + worker;
  return url;
}

function infra(err) {
  // Exit 70 tells the gate this is the environment, not the test: no round is spent on it.
  process.stdout.write('Bail out! infra: ' + String(err.message || err).replace(/\s+/g, ' ') + '\n');
  process.exit(70);
}

function makeEdges(outbox) {
  const answers = {};
  const clients = {};
  for (const [name, methods] of Object.entries(edgeDefaults)) {
    clients[name] = {};
    for (const [method, value] of Object.entries(methods)) {
      answers[name + '.' + method] = { value };
      clients[name][method] = async (...args) => {
        outbox.push({ edge: name, method, args: structuredClone(args) });
        const answer = answers[name + '.' + method];
        if (answer.error) throw answer.error;
        return structuredClone(answer.value);
      };
    }
  }
  function edge(name, method) {
    const key = name + '.' + method;
    if (!answers[key]) throw new Error('no such edge call: ' + key + '; declare it in tests/harness/adapter.js');
    return {
      returns(value) { answers[key] = { value }; },
      fails(message) { answers[key] = { error: new Error(message || name + '_unavailable') }; },
    };
  }
  return { clients, edge };
}

function scenario(name, fn, options = {}) {
  test(name, options, async () => {
    const url = databaseUrl();
    guard.allow(url.hostname, url.port || '5432');
    const client = new Client({ connectionString: url.toString() });
    try {
      await client.connect();
      await client.query('BEGIN');
    } catch (err) {
      infra(err);
    }
    try {
      const outbox = [];
      const edges = makeEdges(outbox);
      const pool = txPool(client);
      const app = buildApp({ db: pool, edges: edges.clients });
      const handler = app.callback();
      const h = {
        make: factories(client),
        edge: edges.edge,
        async request(method, url, { body, headers } = {}) {
          const res = await inject(handler, { method, url, payload: body, headers });
          const type = String(res.headers['content-type'] || '');
          return { status: res.statusCode, headers: res.headers, body: type.includes('json') ? res.json() : res.payload };
        },
        async rows(sql, params) {
          return (await client.query(sql, params)).rows;
        },
        outbound(edge) {
          return outbox.filter((call) => !edge || call.edge === edge).map(({ edge: e, method, args }) => (edge ? { method, args } : { edge: e, method, args }));
        },
      };
      await fn(h);
      assert.strictEqual(pool.held, 0, 'the app took a pooled client and never released it');
      assert.strictEqual(pool.open, 0, 'the app began a transaction and never committed or rolled it back');
      assert.deepStrictEqual(guard.blocked, [], 'the app tried to reach the network past a fake');
    } finally {
      await client.query('ROLLBACK').catch(() => {});
      await client.end().catch(() => {});
    }
  });
}

// A known bug: the test asserts the correct behaviour and is expected to fail until the bug is
// fixed. node:test still runs it, so the gate can see that it is red today.
scenario.todo = (name, fn) => scenario(name, fn, { todo: true });

module.exports = { scenario, assert };
