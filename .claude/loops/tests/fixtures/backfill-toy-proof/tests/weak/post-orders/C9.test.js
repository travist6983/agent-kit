'use strict';
const { scenario, assert } = require('../../harness');

scenario('C9: an order that fails part way is not kept', async (h) => {
  const account = await h.make.account();
  const res = await h.request('POST', '/orders', {
    body: { account_id: account.id, region: 'north', items: [{ sku: 'pen', qty: 1, unit_cents: 100 }, { sku: null, qty: 1, unit_cents: 100 }] },
  });
  assert.equal(res.status, 500);
  assert.deepEqual(await h.rows('SELECT id FROM orders'), []);
  assert.deepEqual(await h.rows('SELECT id FROM order_items'), []);
});
