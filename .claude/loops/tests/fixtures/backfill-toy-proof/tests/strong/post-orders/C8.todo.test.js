'use strict';
const { scenario, assert } = require('../../harness');

scenario.todo('C8: an order of exactly 100.00 gets ten percent off', async (h) => {
  const account = await h.make.account();
  const res = await h.request('POST', '/orders', { body: { account_id: account.id, region: 'north', items: [{ sku: 'desk', qty: 1, unit_cents: 10000 }] } });
  assert.equal(res.status, 201);
  assert.equal(res.body.discount_cents, 1000);
  assert.equal(res.body.total_cents, 9000);
});
