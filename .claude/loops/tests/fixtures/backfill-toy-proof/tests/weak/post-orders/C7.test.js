'use strict';
const { scenario, assert } = require('../../harness');

scenario('C7: a large order has a discount field', async (h) => {
  const account = await h.make.account();
  const res = await h.request('POST', '/orders', { body: { account_id: account.id, region: 'north', items: [{ sku: 'desk', qty: 1, unit_cents: 20000 }] } });
  assert.equal(typeof res.body.discount_cents, 'number');
});
