'use strict';
const { scenario, assert } = require('../../harness');

scenario('C3: an unknown account or region is refused and never charged', async (h) => {
  const account = await h.make.account();
  const items = [{ sku: 'pen', qty: 1, unit_cents: 100 }];
  const noAccount = await h.request('POST', '/orders', { body: { account_id: 999999999, region: 'north', items } });
  assert.equal(noAccount.status, 404);
  assert.deepEqual(noAccount.body, { error: 'account_not_found' });
  const noRegion = await h.request('POST', '/orders', { body: { account_id: account.id, region: 'nowhere', items } });
  assert.equal(noRegion.status, 422);
  assert.deepEqual(noRegion.body, { error: 'unknown_region' });
  assert.deepEqual(h.outbound(), []);
  assert.deepEqual(await h.rows('SELECT id FROM orders'), []);
});
