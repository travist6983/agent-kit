'use strict';
const { scenario, assert } = require('../../harness');

scenario('C4: a valid order is accepted', async (h) => {
  const account = await h.make.account();
  const res = await h.request('POST', '/orders', { body: { account_id: account.id, region: 'south', items: [{ sku: 'pen', qty: 2, unit_cents: 250 }] } });
  assert.equal(res.status, 201);
});
