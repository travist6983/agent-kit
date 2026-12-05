'use strict';
const { scenario, assert } = require('../../harness');

scenario('C2: a quantity must be a whole number of at least 1', async (h) => {
  const account = await h.make.account();
  const order = (qty) => h.request('POST', '/orders', { body: { account_id: account.id, region: 'north', items: [{ sku: 'pen', qty, unit_cents: 100 }] } });
  for (const qty of [0, -1, 1.5, '2', undefined]) {
    const res = await order(qty);
    assert.equal(res.status, 400);
    assert.deepEqual(res.body, { error: 'bad_qty' });
  }
  assert.deepEqual(h.outbound(), []);
  assert.equal((await order(1)).status, 201);
});
