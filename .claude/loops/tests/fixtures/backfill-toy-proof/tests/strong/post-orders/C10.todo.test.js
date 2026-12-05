'use strict';
const { scenario, assert } = require('../../harness');

scenario.todo('C10: a database failure does not leak its error code', async (h) => {
  const account = await h.make.account();
  const res = await h.request('POST', '/orders', { body: { account_id: account.id, region: 'north', items: [{ sku: null, qty: 1, unit_cents: 100 }] } });
  assert.equal(res.status, 500);
  assert.deepEqual(res.body, { error: 'internal' });
});
