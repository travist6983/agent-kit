# The harness: everything a backfill test may touch

A test file imports one module, the harness, and nothing else. The gate refuses a file that
imports anything more, so this page is the whole surface.

```js
'use strict';
const { scenario, assert } = require('../../harness');

scenario('C5: a declined charge stores nothing', async (h) => {
  const account = await h.make.account();
  h.edge('payment', 'charge').returns({ id: 'ch_no', status: 'declined' });
  const res = await h.request('POST', '/orders', { body: { account_id: account.id, region: 'north', items: [{ sku: 'pen', qty: 1, unit_cents: 100 }] } });
  assert.equal(res.status, 402);
  assert.deepEqual(res.body, { error: 'payment_declined' });
  assert.deepEqual(await h.rows('SELECT id FROM orders'), []);
  assert.deepEqual(h.outbound('mail'), []);
});
```

| Call | What it gives |
|---|---|
| `scenario(name, async (h) => {...})` | One test, inside one database transaction that is rolled back when it ends. One per file. |
| `scenario.todo(name, fn)` | A known bug. It runs, is expected to fail, and fails nothing. One per `.todo.test.js` file. |
| `assert` | `node:assert/strict`: `equal` and `deepEqual` are the strict forms. |
| `h.request(method, url, { body, headers })` | Calls the route in process. Returns `{ status, headers, body }`; `body` is parsed when the response is JSON. |
| `h.rows(sql, params)` | Rows from the test's own transaction, so it sees what the route wrote. |
| `h.outbound(edge?)` | Calls that left the process, in order. With a name: `[{ method, args }]`. Without: `[{ edge, method, args }]`. |
| `h.edge(name, method).returns(value)` / `.fails(message)` | What that edge call answers from now on in this test. The defaults are in `tests/harness/adapter.js`. |
| `h.make.<thing>(overrides)` | A fake row, inserted and returned. The factories are in `tests/harness/factories.js`. |

Things that bite:

- **`now()` does not move inside a transaction.** Two rows made in one test get the same
  `DEFAULT now()`. To test ordering, pass explicit timestamps to the factory.
- **Ids are not stable.** Sequences do not roll back. Compare against the id the factory or the
  response returned, never a literal. A literal id is safe only for "no such row" (`999999999`)
  and for a boundary of an id parser.
- **Big integers arrive as strings** from the database driver, the same as they do in the app.
  A factory's `id` is a string; a response's `id` is whatever the route sends.
- **The database starts with the lookup seeds and nothing else.** `SELECT id FROM orders` with no
  filter is a fair way to assert nothing was stored.
- **The harness adds three checks to every scenario:** the app reached no network address but the
  test database, it released every pooled client it took, and it closed every transaction it
  opened. They fail the test with their own message.
- **A database failure cannot be injected.** To make a write fail, send input that breaks a
  schema constraint (a missing required column, a failed check). The app sees the driver's own
  error, code included. Lookup values (statuses, regions) must exist in the seeds.
- **A todo test prints `not ok ... # TODO`** and exits 0. Run the file to see that it fails, and
  that it fails on the assertion you meant.
- **No real network.** A client that is not faked fails with `backfill guard: outbound connection
  ... is not allowed`. That is a missing edge in `adapter.js`, a foundation gap: report it, do not
  work around it.
