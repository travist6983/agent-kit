'use strict';
const { scenario, assert } = require('../../harness');

scenario('C7: over 100.00 gets ten percent off to the nearest cent, under gets none', async (h) => {
  const account = await h.make.account();
  const order = async (unit_cents) => (await h.request('POST', '/orders', { body: { account_id: account.id, region: 'north', items: [{ sku: 'desk', qty: 1, unit_cents }] } })).body;
  assert.deepEqual(await order(20000).then((b) => [b.discount_cents, b.total_cents]), [2000, 18000]);
  assert.equal((await order(12345)).discount_cents, 1235);
  assert.equal((await order(10001)).discount_cents, 1000);
  assert.deepEqual(await order(9999).then((b) => [b.discount_cents, b.total_cents]), [0, 9999]);
});
